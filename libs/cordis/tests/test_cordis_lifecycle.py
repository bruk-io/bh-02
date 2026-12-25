"""Algorithm 5's shell: the four states, the inertia check, unload→reload chaining, Line 25's
drain ahead of the recovery, the §4.4 Failure route, revision through `remove`, the
quiescence barrier (`settle`/`idle`/`shutdown`) and §2.5a's positional claims.

Every test drives the **real** `Runtime` from the bootstrap — `runtime.root.use(...)`, which
§2.4 licenses — and asserts on what the public surface of `Runtime`, `Fiber` and `Context`
shows. `conftest`'s fakes are deliberately unused here: they record calls, and what is under
test is Algorithm 5 actually happening.

Three mechanisms this file uses repeatedly, each explained once:

- **`quiesce`** is the barrier §4.2 prescribes: `idle()` *and* `settle()`, because quiescence is
  the fiber-level transition and an armed `ctx.effect` iterator is not counted (§1.10c). It
  loops because awaiting one task routinely spawns another — an armed `use` callback inserts a
  row and refreshes it, which spawns a transition, which arms the child's effects — and it is
  bounded by `asyncio.timeout`, so a hang is a failure rather than a stuck suite.
- **`Watch`** samples a fiber's `state` once per event-loop turn and records every change. It is
  how the positional claims of §2.5a are asserted: "the vacuous UNLOADING never happens" and
  "reload chains into unload with no idle tick" are claims about the *sequence* of tags, and
  `divert` writes a tag and spawns a task in one await-free block, so a transition that is
  entered at all is visible for at least one turn. Its task is created with
  `asyncio.create_task` and not through `runtime.spawn`, so `idle()` never waits on it.
- **`Probe`** is the config of every component written in this file: a name, the shared ordered
  log each step appends to, an optional gate a step blocks on, and a `cells` dict a component
  publishes its own `ctx` and `set` handles into — which is what lets a test withdraw and
  reinstall a binding from outside the iteration (§2.5a's withdraw-and-reinstall round trip)
  without reaching into a `_name`. Catalogue components are used wherever one fits; they report
  to `conftest`'s `Ledger` instead, which is the acquire/release exactness claim.
"""

import asyncio
import contextlib
import gc
import weakref
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from libs.cordis.tests.conftest import (
    CACHE,
    DB,
    LEFT,
    LOG,
    RIGHT,
    FakeContext,
    FakeFiber,
    Ledger,
    ToyConfigFactory,
)
from libs.cordis.tests.cordis_catalogue import CONFLUENT, CYCLE, FAILING

from cordis import (
    Component,
    CordisError,
    DeadContext,
    Effect,
    EffectAbandoned,
    Fiber,
    FiberLike,
    FiberState,
    Impl,
    Inspection,
    Instantiation,
    Inverse,
    Key,
    NoTarget,
    Realm,
    RecoveryFailed,
    Runtime,
    StrayCancellation,
    Target,
    UndeclaredAccess,
    component,
)
from cordis.decisions import Quiescence, digest, provided, quiet

PATIENCE = 5.0
"""The outer bound on every wait in this file. No test sleeps for timing; the gates are
`asyncio.Event`s a test opens, so this only ever fires on a genuine hang."""


# --- the harness ---------------------------------------------------------------------------


@pytest.fixture
def runtime() -> Runtime:
    """A fresh `Runtime`, built outside the event loop like any other value.

    `Runtime.__init__` touches no loop — the root marker and its context are plain objects and
    the task factory reaches for the running loop only inside `spawn` — so this is an ordinary
    synchronous fixture.
    """
    return Runtime()


@pytest.fixture
def log() -> list[str]:
    """The ordered event log this file's components append to."""
    return []


@dataclass(frozen=True, slots=True)
class Probe:
    """The config of every component written in this file (the module docstring says why)."""

    name: str
    log: list[str]
    gate: asyncio.Event | None = None
    cells: dict[str, Any] = field(default_factory=dict)


def row(fiber: FiberLike, /) -> Fiber:
    """The concrete `Fiber` a `ctx.use` returned.

    `Context.use` answers a `FiberLike`, which carries Definition 49's fields but not
    `Fiber.retire` or `Fiber.__await__`; every fiber a `Runtime` builds is a `Fiber`, and this
    is where that is stated once instead of at each call.
    """
    assert isinstance(fiber, Fiber)
    return fiber


def tag(fiber: FiberLike, /) -> FiberState:
    """A fiber's current tag, read through a call so an earlier assertion does not narrow it.

    `FiberLike.state` is a mutable attribute and mypy keeps the literal one `assert` narrowed
    it to across the awaits that follow, so a second `assert fiber.state is …` in the same test
    reads as a non-overlapping identity check. The tag moves because that is what Algorithm 5
    does to it; this is how a test says so twice.
    """
    return fiber.state


def goal(fiber: FiberLike, /) -> Target | NoTarget:
    """A fiber's current target, read through a call for the reason `tag` reads the tag that
    way: Algorithm 5 Line 4 rewrites the field, and mypy keeps what an earlier assertion
    narrowed it to."""
    return fiber.target


def written(
    *,
    inject: Iterable[Key[Any, Any]] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
) -> Callable[[Callable[[Any, Probe], Effect]], Component[Probe]]:
    """`@component` with this file's own config type fixed, which is what keeps it checked.

    `cordis_catalogue._toy` carries the full explanation: `component` is a two-call decorator
    and mypy solves a generic function's type variables at the *outer* call, so
    `component(provide=(DB,))` fixes `C` before it ever sees the decorated function and every
    component below would be a `Component[Never]`. Naming the concrete config in this return
    type solves `C` from that context instead, which is the same fix in the one shape a
    decorator can take.
    """
    return component(inject=inject, provide=provide, name=name)


def named(components: tuple[Component[Any], ...], name: str, /) -> Component[Any]:
    """One catalogue component out of a partition: its members are module-private there."""
    for candidate in components:
        if candidate.name == name:
            return candidate
    raise AssertionError(f"no component named {name!r} in this partition")


def settled(runtime: Runtime, /) -> bool:
    """Whether every row is at a settled tag with no transition handle left."""
    return all(
        fiber.inertia is None and fiber.state in (FiberState.INACTIVE, FiberState.ACTIVE)
        for fiber in runtime.rows()
    )


def is_quiet(runtime: Runtime, /) -> bool:
    """`quiet(γ)` (eq. 49) over the live registry, through `decisions.quiet` itself.

    Projecting the rows here rather than asserting on states by hand is what makes
    "`settle()` agrees with `decisions.quiet` by construction" (§1.10c) a checked claim: the
    predicate under test is the paper's, not a restatement of it.
    """
    return quiet(
        Quiescence(
            uid=fiber.uid,
            state=fiber.state,
            has_outcome=fiber.outcome is not None,
            target=fiber.target,
            committed=digest(fiber.committed) if fiber.committed is not None else NoTarget,
        )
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
    """A record of every change to one fiber's `state`, sampled once per event-loop turn."""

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
        """Stop sampling and take the final tag, so the record ends where the test does."""
        self._stop.set()
        await self._task
        self._sample()

    def after(self, state: FiberState, /) -> list[FiberState]:
        """The tags recorded from the first occurrence of `state` onward."""
        return self.seen[self.seen.index(state) :]


# --- the components written for this file --------------------------------------------------


@written(provide=(DB,), name="db_source")
async def _db_source(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A provider of `DB` that publishes its own context and its `set` handle.

    The two cells are what let a test withdraw the binding (`await cells["handle"]()`) and
    install it again (`cells["ctx"].set(DB, ...)`) from outside the iteration, which is the
    withdraw-and-reinstall round trip §2.5a names as the way a replacement propagates. Calling
    `ctx.set` from outside is licensed while the fiber is ACTIVE (OD-7 refuses only an
    UNLOADING or INACTIVE one).
    """
    config.cells["ctx"] = ctx
    config.cells["handle"] = ctx.set(DB, "db")
    config.log.append(f"{config.name}:install")

    def release() -> None:
        # Recorded here rather than logged, so Line 26's position is assertable without
        # disturbing the event order every other test reads: Line 27's reset and Line 28's
        # discard both happen *after* every inverse has run (paper line 3288).
        config.cells["at_release"] = (ctx.fiber.committed, len(ctx.fiber.dispose.chain))
        config.log.append(f"{config.name}:release")

    yield release


@written(inject=(DB,), name="db_reader")
async def _db_reader(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A consumer of `DB` whose inverse reads the key it declared, during its own teardown.

    That read is Theorem 70's third clause — "a fiber reads the same bindings for as long as it
    is loaded, its own teardown included" (paper line 3288) — and it is only true because
    Algorithm 5 Line 28 discards `committed` after Line 26 has run every inverse.
    """
    config.log.append(f"{config.name}:apply:{ctx[DB]}")

    def release() -> None:
        config.log.append(f"{config.name}:release:{ctx[DB]}")

    yield release


@written(inject=(DB,), name="gated_reader")
async def _gated_reader(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A consumer whose load blocks between two steps, so a test can act mid-LOADING.

    The first step yields a real inverse, so the partial accumulator a diverted or failed load
    carries is observable (§2.1); the second step is where the guard is consulted again, which
    is the iteration-level landing alternative of L-Divert.
    """
    config.log.append(f"{config.name}:step1:{ctx[DB]}")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release
    if config.gate is not None:
        await config.gate.wait()
    config.log.append(f"{config.name}:step2")
    yield None


@written(inject=(DB,), name="gated_release")
async def _gated_release(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A consumer whose *inverse* blocks, so a test can act while it is mid-UNLOADING."""
    config.log.append(f"{config.name}:apply")

    async def release() -> None:
        config.log.append(f"{config.name}:release:begin")
        if config.gate is not None:
            await config.gate.wait()
        config.log.append(f"{config.name}:release:end")

    yield release


@written(inject=(DB,), name="bad_release")
async def _bad_release(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A consumer whose inverse raises: §2.9's bad inverse, carried as a `"recovery"` outcome.

    Its failure must **not** withhold re-entry (paper line 2910 withholds it from "an effect
    function that raised"), which is the distinction `Origin` exists for.
    """
    config.log.append(f"{config.name}:apply")

    def release() -> None:
        config.log.append(f"{config.name}:release")
        raise RuntimeError(f"{config.name}'s inverse refused to release")

    yield release


@written(inject=(DB,), name="failing_reader")
async def _failing_reader(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A consumer whose **second** iteration raises, so it fails holding a non-⊥ target.

    The one shape that reaches R-H's case: a fiber that settles INACTIVE carrying an
    `"iteration"` outcome *while its declared key still has an ACTIVE provider*, so Line 4's
    unconditional recomputation has something other than ⊥ to record. A component that
    declares nothing (the catalogue's `raises_on_second_iteration`) can only ever recompute
    `frozendict()` and witnesses none of it.
    """
    config.log.append(f"{config.name}:apply:{ctx[DB]}")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release
    raise RuntimeError(f"{config.name} failed on its second iteration")


@written(provide=(CACHE,), name="parent_of_reader")
async def _parent_of_reader(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A fiber that both **provides** a key and instantiates a child of its own.

    It is §2.4's end-to-end case: `use`'s callback re-checks O-Insert's premise and only then
    inserts, so a provider's own `ctx.use` must not read as a conflict with itself. With the
    other order — insert, then re-check — `plan_insert` sees this fiber's own `Claim` and every
    `use` with a non-empty provision takes the Failure route.
    """
    ctx.set(CACHE, f"cache:{config.name}")
    config.log.append(f"{config.name}:install")
    child = Probe(name=f"{config.name}/child", log=config.log)
    config.cells["child"] = ctx.use(_db_reader, child)

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(name="gated_parent")
async def _gated_parent(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A parent whose child's *inverse* blocks, so a test can retire it mid-unload."""
    child = Probe(name=f"{config.name}/child", log=config.log, gate=config.gate)
    config.cells["child"] = ctx.use(_gated_release, child)

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(name="effect_armer")
async def _effect_armer(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A component whose own load finishes while an armed `ctx.effect` iterator keeps running.

    This is the shape §1.10c's quiescence ruling is about: counting every spawned task would
    mean the canonical plugin — yield the inverse, then loop until cancelled — never lets
    `settle()` return at all, so only `spawn_transition`'s tasks are counted and store
    stability after `settle()` is not guaranteed.
    """

    async def background() -> AsyncIterator[Inverse | None]:
        config.log.append(f"{config.name}:effect:step1")
        yield None
        if config.gate is not None:
            await config.gate.wait()
        config.log.append(f"{config.name}:effect:step2")
        yield None

    ctx.effect(background, label=f"{config.name}:background")
    config.log.append(f"{config.name}:apply")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(provide=(DB,), name="watching_source")
async def _watching_source(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """§1.10c's canonical plugin shape, as a provider: a background effect that never finishes.

    `provide=(DB,)` and the `ctx.set` are what make the stranding visible rather than merely
    slow — the `set`'s withdrawal sits *behind* the watcher's dispose in the fiber's one LIFO
    chain, so an unbounded Line 15 left a binding in the store with nothing able to take it
    out.
    """

    async def watcher() -> AsyncIterator[Inverse | None]:
        config.log.append(f"{config.name}:watch:up")
        yield lambda: config.log.append(f"{config.name}:watch:down")
        await asyncio.Event().wait()  # loop until cancelled: this step never finishes
        yield None

    ctx.set(DB, "db")
    ctx.effect(watcher, label=f"{config.name}:watcher")
    config.log.append(f"{config.name}:apply")
    yield lambda: config.log.append(f"{config.name}:release")


@written(name="slow_effect")
async def _slow_effect(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A component whose tracked effect's **inverse** blocks, so a teardown outlives a grace.

    The inverse of a `ctx.effect` runs inside the short-lived `recover` task `engine.arm`
    spawns with `undoing=True` (Algorithm 1 Lines 15-16), which is the task `shutdown` is
    forbidden to cancel: it is where the inverses actually run.
    """

    def start() -> Inverse:
        config.log.append(f"{config.name}:effect:start")

        async def stop() -> None:
            config.log.append(f"{config.name}:effect:stop:begin")
            if config.gate is not None:
                await config.gate.wait()
            config.log.append(f"{config.name}:effect:stop:end")

        return stop

    ctx.effect(start, label=f"{config.name}:slow")
    config.log.append(f"{config.name}:apply")
    yield None


@written(name="effect_raiser")
async def _effect_raiser(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A component whose armed `ctx.effect` callback raises after its own load has finished.

    §2.1's route: the raise reaches the fiber **when it happens** (`Context._failed` records it
    as an `"iteration"` outcome and diverts to ⊥), not at disposal, where it would be reported
    as a recovery failure of a fiber that read as healthy in between.
    """

    def exploding() -> Inverse | None:
        config.log.append(f"{config.name}:effect:raise")
        raise RuntimeError(f"{config.name}'s effect could not start")

    ctx.effect(exploding, label=f"{config.name}:exploding")
    config.log.append(f"{config.name}:apply")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(name="undeclared_reader")
async def _undeclared_reader(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A component that reads a key it never declared: Algorithm 6's `UndeclaredAccess`.

    §2.6 rules that this routes through §4.4's Failure path rather than crashing the process,
    because the alternative makes one component's authoring mistake fatal to every sibling.
    """
    config.log.append(f"{config.name}:apply")
    _ = ctx[CACHE]
    yield None


@written(provide=(LOG,), name="mutating_source")
async def _mutating_source(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A provider of a **mutable** value, which is what an in-place self-overwrite is.

    Paper lines 3277-3279 say a provider that overwrites its own binding is not *observed*;
    lines 1829-1830 say the value a dependent reads is reached *through* the view, since the
    provider's table holds it. Both hold at once only because `fiber.committed` and the store
    slot are the same `Impl` object (R-C), so the mutation is visible and nothing reloads.
    """
    entries: list[str] = ["first"]
    config.cells["entries"] = entries
    ctx.set(LOG, entries)
    config.log.append(f"{config.name}:install")
    yield None


@written(inject=(LOG,), name="log_reader")
async def _log_reader(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A consumer of the mutable binding, counting its own applications."""
    config.log.append(f"{config.name}:apply:{list(ctx[LOG])}")
    yield None


@written(name="inert")
async def _inert(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A fiber that declares and provides nothing, so no store change ever moves its target.

    It stands in for "some other ACTIVE fiber" wherever a test has to attribute a forged
    binding to one: a fiber that *declared* the key instead would be its own provider the
    moment the binding were attributed to it, and would collapse to ⊥ as soon as it left
    ACTIVE (eq. 46's `σ_γ` is the union over ACTIVE fibers alone).
    """
    config.log.append(f"{config.name}:apply")
    yield None


@written(provide=(DB,), name="isolated_source")
async def _isolated_source(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A provider that installs `DB` at a realm **it chooses itself**, inside its own `apply`.

    §9.8's blessed shape (`ctx.isolate(k, s).set(k, v)`, the one the loader's `pin_two` uses):
    the binding sits at `cells["realm"]` while the fiber's own context still resolves `DB` to
    `DB.own_realm`, so the realm the provision is *reachable* at and the realm the provider's
    own table gives it differ — which is what §10.1 is about. `cells["realm"]` is read rather
    than hard-coded so one component serves every realm a test needs.

    Its load blocks on `config.gate` when the test supplies one, **before** the first yield, so
    the fiber is still LOADING when its binding is already in the store: that is the window in
    which a dependent's own refresh resolves ⊥ (eq. 46's `σ_γ` is over ACTIVE fibers alone) and
    Algorithm 5 Line 19's notify is the only thing that can ever wake it.
    """
    config.cells["handle"] = ctx.isolate(DB, config.cells["realm"]).set(DB, "db")
    config.log.append(f"{config.name}:install")
    if config.gate is not None:
        await config.gate.wait()

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(provide=(CACHE,), name="cache_at_realm")
async def _cache_at_realm(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A provider of **`CACHE`** that installs it at the realm `cells["realm"]` names.

    The second key at a realm a `DB` dependent also resolves to: the store is keyed by realm
    alone and "two keys sharing a realm sharing one binding is Definition 24's whole mechanism"
    (paper line 1082), so a `DB` declaration isolated to that realm resolves *through this
    binding*. Its withdrawal notifies `CACHE`, which such a dependent does not declare, so
    Algorithm 3 Line 5's membership half filters it out — which is what makes the swap in
    `test_a_swapped_provider_leaves_service_before_the_next_episode` a non-⊥ to non-⊥ move.
    """
    config.cells["handle"] = ctx.isolate(CACHE, config.cells["realm"]).set(CACHE, "cache")
    config.log.append(f"{config.name}:install")
    yield None


@written(inject=(DB,), provide=(DB,), name="relay")
async def _relay(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A fiber that **declares a key it also provides**, at two different realms.

    `k ∈ d_n ∩ p_n` is legal: eq. 50's `∃m ≠ n` cannot express self-reliance, so no premise
    forbids the overlap and nothing in the port validates it (§10.2). It reads `DB` at the
    realm its own context gives it — the test instantiates it on `root.isolate(DB, …)` — and
    installs its own `DB` at `cells["realm"]`, which is how one fiber comes to be both a
    provider and a dependent of the same key without being its own provider.
    """
    config.log.append(f"{config.name}:apply:{ctx[DB]}")
    config.cells["handle"] = ctx.isolate(DB, config.cells["realm"]).set(DB, f"relayed:{ctx[DB]}")

    def release() -> None:
        config.log.append(f"{config.name}:release")

    yield release


@written(provide=(RIGHT,), name="right_source")
async def _right_source(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A third provider that frees the satisfiable half of §6.5's `≺` cycle."""
    ctx.set(RIGHT, "right")
    config.log.append(f"{config.name}:install")
    yield None


# --- Algorithm 4's shell: the cascade and the self-provision case --------------------------


async def test_instantiation_cascades(runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory) -> None:
    """Algorithm 4: one effect on the parent, and retiring the parent cascades into the child.

    An instantiation is an ordinary tracked effect of the parent (Definition 52), so the
    child's O-Retire is on the parent's accumulator and nothing else has to know about it.
    """
    parent = named(CONFLUENT, "self_instantiating_parent")
    fiber = row(runtime.root.use(parent, toy_config("parent")))
    await quiesce(runtime)

    children = tuple(r for r in runtime.rows() if r.uid != fiber.uid)
    assert len(children) == 1
    assert tag(fiber) is FiberState.ACTIVE
    assert tag(children[0]) is FiberState.ACTIVE
    assert ledger.live("parent") == 1
    assert ledger.live("parent/child") == 1

    fiber.retire()
    await quiesce(runtime)

    assert tag(fiber) is FiberState.INACTIVE
    assert tag(children[0]) is FiberState.INACTIVE
    assert children[0].retired is True
    assert ledger.balanced()


async def test_a_provider_with_its_own_use_reaches_active(runtime: Runtime, log: list[str]) -> None:
    """§2.4: `use`'s callback re-checks O-Insert's premise **then** inserts, with no self-filter.

    The owed end-to-end test: a fiber with a non-empty provision that calls `ctx.use` reaches
    ACTIVE. Under the other order the re-check reads the inserting fiber's own `Claim` —
    `plan_insert` has no `m ≠ n` conjunct and cannot have one — so this would raise
    `ProvisionConflict` against itself and take the Failure route.
    """
    probe = Probe(name="provider", log=log)
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    parent = row(runtime.root.use(_parent_of_reader, probe))
    await quiesce(runtime)

    child = row(probe.cells["child"])
    assert tag(source) is FiberState.ACTIVE
    assert tag(parent) is FiberState.ACTIVE
    assert parent.outcome is None
    assert tag(child) is FiberState.ACTIVE
    assert "provider:install" in log


# --- Algorithm 3: the notification round ---------------------------------------------------


async def test_notify_and_target_read_the_realm_table(runtime: Runtime, log: list[str]) -> None:
    """§2.3: `notify` builds Algorithm 3 Line 5's realm half over the **notifying** context's
    resolved table and projects every candidate with that row's own — and `target_view` resolves
    each declaration at the realm its fiber's context gives it.

    The wiring is this unit's and nothing in `test_cordis_decisions.py` can check it:
    `realm_test` and `candidates` are tested there over tables handed to them, so swapping the
    two sides — closing over a candidate's table, or projecting the notifier's onto every
    candidate — passes every pure test and makes realm isolation vanish. Here a dependent
    isolated to `elsewhere` is not satisfied by a provider at `DB.own_realm` (eq. 48 read
    through `ρ`), is not selected by that provider's notification (Line 5's second conjunct),
    and loads the moment a provider appears at its own realm.
    """
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    near = row(runtime.root.use(_db_reader, Probe(name="near", log=log)))
    elsewhere = Realm("elsewhere")
    far = row(runtime.root.isolate(DB, elsewhere).use(_db_reader, Probe(name="far", log=log)))
    await quiesce(runtime)

    assert tag(near) is FiberState.ACTIVE
    assert tag(far) is FiberState.INACTIVE  # `DB` at `elsewhere` has no provider at all
    assert goal(far) is NoTarget
    assert "far:apply:db" not in log

    refreshed = runtime.notify(runtime.root, frozenset({DB}))
    assert near in refreshed  # the notifier resolves `DB` to the realm `near` declares it at
    assert far not in refreshed  # and not to the one `far` declares it at

    far_probe = Probe(name="far-source", log=log)
    far_source = row(runtime.root.isolate(DB, elsewhere).use(_db_source, far_probe))
    await quiesce(runtime)

    assert tag(far) is FiberState.ACTIVE
    assert goal(far) == frozendict({DB: far_source.uid})
    assert goal(near) == frozendict({DB: source.uid})
    assert runtime.store[elsewhere].fiber is far_source
    assert runtime.store[DB.own_realm].fiber is source
    assert log.count("near:apply:db") == 1  # the isolated provider's notify never woke it
    assert is_quiet(runtime)


async def test_notify_takes_a_substituted_test(runtime: Runtime, log: list[str]) -> None:
    """§1.10c: the three-argument form Algorithm 7 Line 18 requires, and what it may replace.

    Line 18 substitutes its own predicate "in place of the realm test of Algorithm 3", which is
    Line 5's **second** conjunct alone: the membership half is `decisions.candidates`' own, so
    nothing a caller passes can drop it. Both halves are checked here, because U16 passes
    `composition.affected` through this parameter and a `notify` that applied the substituted
    test *instead of* the whole of Line 5 would refresh a fiber that never declared the key.
    """
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    reader = row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)

    assert runtime.notify(runtime.root, frozenset({DB}), lambda candidate, key: False) == frozenset()
    chosen = runtime.notify(runtime.root, frozenset({DB}), lambda candidate, key: True)
    assert chosen == frozenset({reader})  # `source` provides `DB` and declares nothing
    assert source not in chosen
    assert log.count("reader:apply:db") == 1  # every refresh was Line 3's no-op
    assert is_quiet(runtime)


async def test_line_19_notifies_at_the_realm_the_binding_sits_at(runtime: Runtime, log: list[str]) -> None:
    """§10.1: Line 19's realm test is read at the realm the provider's **binding** is reachable
    at, not at the realm the provider's own context resolves.

    The provider installs `DB` at `tenant` from inside its own `apply` (§9.8's shape) and only
    then reaches ACTIVE, so the dependent declared at `tenant` has already refreshed against a
    store whose only `DB` belongs to a LOADING fiber and recorded ⊥. Line 19 is then the one
    thing that can wake it — and with the test built from `fiber.ctx` (which resolves `DB` to
    `DB.own_realm`, not to `tenant`) `decisions.candidates` rejected exactly the dependents
    holding the binding: the dependent stayed INACTIVE for ever with a satisfied environment
    while `quiet` was true, i.e. Theorem 73(1) falsified at a reachable state and silently.
    """
    tenant = Realm("tenant")
    gate = asyncio.Event()
    source = row(
        runtime.root.use(_isolated_source, Probe(name="src", log=log, gate=gate, cells={"realm": tenant}))
    )
    reader = row(runtime.root.isolate(DB, tenant).use(_db_reader, Probe(name="reader", log=log)))
    async with asyncio.timeout(PATIENCE):
        while "src:install" not in log:
            await asyncio.sleep(0)
        # Not `idle()`: the provider's own transition is holding the gate. The wait is for the
        # reader's `use` callback, which inserts the row and refreshes it in one synchronous
        # block — and that refresh having **already happened** is this test's precondition. A
        # reader whose callback had not fired yet would read INACTIVE at ⊥ too, and would then
        # load from its own first refresh after the gate opened, with Line 19 never mattering.
        while reader not in runtime.rows():
            await asyncio.sleep(0)

    assert tag(source) is FiberState.LOADING  # the binding is installed, the fiber is not up
    assert tag(reader) is FiberState.INACTIVE  # its provider is not ACTIVE, so its view is ⊥
    assert goal(reader) is NoTarget  # recorded by its own refresh, not Definition 49's ⊥

    gate.set()  # the provider reaches ACTIVE and Line 19 fires
    await quiesce(runtime)

    assert tag(source) is FiberState.ACTIVE
    assert tag(reader) is FiberState.ACTIVE
    assert goal(reader) == frozendict({DB: source.uid})
    assert "reader:apply:db" in log
    assert is_quiet(runtime)


async def test_line_25_drains_the_dependents_of_a_self_isolated_binding(
    runtime: Runtime, log: list[str]
) -> None:
    """§10.1 again, at Line 25: the guard on L-Unload holds for a dependent of a provision the
    provider installed at a realm of its own choosing.

    Theorem 70(2) / paper lines 1852-1856: a provider's inverses must not run while a fiber
    that reads its binding is still loaded. With Line 25's realm test read at `fiber.ctx` the
    dependent was not a candidate at all, so nothing was drained and the provider's `close()`
    ran **before** the dependent handed its connections back — the exact inversion the guard
    exists to prevent, on a composition §4.4 Isolation admits.
    """
    tenant = Realm("tenant")
    source = row(runtime.root.use(_isolated_source, Probe(name="src", log=log, cells={"realm": tenant})))
    reader = row(runtime.root.isolate(DB, tenant).use(_db_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)
    assert tag(reader) is FiberState.ACTIVE  # it reads the provider's binding at `tenant`

    source.retire()
    await quiesce(runtime)

    assert tag(source) is FiberState.INACTIVE
    assert tag(reader) is FiberState.INACTIVE
    assert log.index("reader:release:db") < log.index("src:release")
    assert dict(runtime.store) == {}
    assert is_quiet(runtime)


async def test_a_fiber_is_not_its_own_dependent(runtime: Runtime, log: list[str]) -> None:
    """§10.2: Line 25's drain excludes the unloading fiber itself.

    `k ∈ d_n ∩ p_n` is legal (eq. 50 quantifies over `m ≠ n`, so self-reliance is not
    expressible) and Line 5's two conjuncts both hold of the notifier, so the row selected its
    own transition and `gather` awaited the task it was running in: UNLOADING for ever,
    `settle()` and `await fiber` never returning, `remove` refusing, the binding left in the
    store and the inverses never run. The only escape was `shutdown`'s cancel-after-grace,
    which before §10.3 discarded the same chain unrun.

    The state it takes is a fiber holding a binding of a key **at the realm it declares that
    key at**, which is what makes it a candidate of its own notification. The binding is
    attributed with `commit`, for the reason `test_a_lost_reload_race_still_reaches_active`
    forges one that way: those are the two steps `Context.set`'s own callback takes, and the
    live route to the same state — a `ctx.set` at the declared realm once the previous provider
    has withdrawn — cannot be reached through a public call in one turn, because the withdrawal
    diverts this fiber in the same synchronous notification that frees the slot.

    `quiesce` is bounded, so the deadlock reads as a failing test rather than a stuck suite.
    """
    shared, mine = Realm("shared"), Realm("mine")
    row(runtime.root.use(_isolated_source, Probe(name="src", log=log, cells={"realm": shared})))
    relay = row(
        runtime.root.isolate(DB, shared).use(_relay, Probe(name="relay", log=log, cells={"realm": mine}))
    )
    await quiesce(runtime)

    assert tag(relay) is FiberState.ACTIVE
    assert "relay:apply:db" in log
    assert set(runtime.store) == {shared, mine}

    # `DB` at `shared` is now this fiber's own, and `shared` is where it declares `DB`.
    runtime.commit(runtime.store | {shared: Impl(DB, "db", relay, relay.ctx)})
    relay.retire()
    await quiesce(runtime)

    assert tag(relay) is FiberState.INACTIVE  # it is not waiting on itself
    assert relay.inertia is None
    assert "relay:release" in log  # Line 26 ran, which the deadlock never reached
    assert mine not in runtime.store  # and the provision it really installed is withdrawn
    assert set(runtime.store) == {shared}  # the forged one has no inverse to withdraw it
    assert is_quiet(runtime)


# --- Algorithm 5 Lines 1-11: idempotence, the inertial no-op, L-Begin ----------------------


async def test_refresh_idempotence_and_inertia(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5 Line 3 and Line 5: `refresh` is idempotent, and an inertial `refresh`
    records the target and spawns nothing.

    Line 3's idempotence is what lets `notify` hand `refresh` the whole registry (paper line
    3142); Line 5 is the whole mechanical content of inertia — a transition in flight is not
    joined by a second, it observes the new target at its own exit.
    """
    gate = asyncio.Event()
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    reader = row(runtime.root.use(_gated_reader, Probe(name="reader", log=log, gate=gate)))
    async with asyncio.timeout(PATIENCE):
        while tag(reader) is not FiberState.LOADING or "reader:step1:db" not in log:
            await asyncio.sleep(0)

    # Line 5: a refresh while the transition is in flight records and spawns nothing.
    in_flight = reader.inertia
    assert in_flight is not None
    recorded = reader.target
    runtime.refresh(reader)
    assert reader.inertia is in_flight
    assert reader.target == recorded

    gate.set()
    await quiesce(runtime)
    assert tag(reader) is FiberState.ACTIVE

    # Line 3: an unchanged target is a no-op, so `apply` does not run again.
    applications = log.count("reader:step1:db")
    settled_target = reader.target
    runtime.refresh(reader)
    runtime.refresh(reader)
    await quiesce(runtime)

    assert tag(reader) is FiberState.ACTIVE
    assert reader.inertia is None
    assert reader.target == settled_target
    assert log.count("reader:step1:db") == applications
    assert tag(source) is FiberState.ACTIVE


async def test_commit_is_synchronous_with_the_snapshot(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5 Lines 13-14: `ω` is the resolution the **decided** target was computed
    against, committed before Line 15 runs and in one await-free block with the snapshot.

    Observed from inside the iteration, which is the only place the pair is visible: the view
    on the fiber digests to exactly the target the fiber is running against, and a store change
    during the load does not rewrite it (Line 28 discards it, nothing re-resolves it).
    """
    gate = asyncio.Event()
    probe = Probe(name="reader", log=log, gate=gate)
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    reader = row(runtime.root.use(_gated_reader, probe))
    async with asyncio.timeout(PATIENCE):
        while "reader:step1:db" not in log:
            await asyncio.sleep(0)

    committed = reader.committed
    assert committed is not None
    assert digest(committed) == reader.target == frozendict({DB: source.uid})
    assert committed[DB] is runtime.store[DB.own_realm]  # the same `Impl`, by reference (R-C)

    # The store moves under the running load: the committed view is unchanged, because it is
    # the view and not the store that a loaded fiber reads (Line 28 discards it, nothing
    # re-resolves it).
    await source_probe.cells["handle"]()
    assert DB.own_realm not in runtime.store
    assert reader.committed is committed
    assert digest(committed) == frozendict({DB: source.uid})

    gate.set()
    await quiesce(runtime)
    assert tag(reader) is FiberState.INACTIVE
    assert reader.committed is None


async def test_unresolved_reload_takes_no_l_begin(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5 Line 13: a `resolve` of `None` means **no L-Begin at all**.

    The window is the port's own: between `divert`'s spawn and the task's first line a provider
    can enter UNLOADING. `apply` must not run (Theorem 70(1): no L-Begin at a state that does
    not satisfy `d_n`), the fiber goes back to Definition 49's fresh tuple — INACTIVE, ⊥,
    `committed` and `inertia` cleared — and the explicit `refresh` leaves it re-startable.
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    await quiesce(runtime)
    assert tag(source) is FiberState.ACTIVE

    reader = row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
    await asyncio.sleep(0)  # the armed `use` callback inserts, refreshes and spawns the reload
    assert tag(reader) is FiberState.LOADING
    assert goal(reader) != NoTarget

    watch = Watch(reader)
    source.retire()  # the provider leaves `σ_γ` before the reader's reload task runs
    await quiesce(runtime)
    await watch.close()

    assert "reader:apply:db" not in log  # no L-Begin: `apply` never ran
    assert tag(reader) is FiberState.INACTIVE
    assert goal(reader) is NoTarget
    assert reader.committed is None
    assert reader.inertia is None
    assert reader.outcome is None
    assert is_quiet(runtime)

    # The vacuous UNLOADING never happens, asserted two ways. The `Watch` is the positional
    # reading, and it is the weaker one: a transition whose drain has no dependent and whose
    # accumulator is empty never suspends, so it could begin and end inside one task step and
    # be missed between two samples. `Accumulator.reset` is the deterministic reading — Line
    # 27 is the one write that closes an episode, and it bumps the epoch — so an unload that
    # ran at all is visible here however briefly it held the tag.
    assert FiberState.UNLOADING not in watch.seen
    assert reader.dispose.epoch == 0
    assert reader.dispose.chain == ()


async def test_a_lost_reload_race_still_reaches_active(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5's early return re-decides, so a fiber whose `reload` lost the race still
    reaches ACTIVE **without a further notify**.

    The second half of §2.5's ruling. A notify lands while the reload task is merely queued, so
    `decide_refresh` answers `"record"` and writes the *new* target T2; the task then takes the
    early return because the live view no longer matches the target it was spawned against. With
    the decided target left recorded, the next `refresh` would compare equal, answer `"none"`,
    and the fiber would sit INACTIVE for ever with an environment satisfied at T2. Writing ⊥ and
    re-`refresh`ing closes it, and the only notification in this test happens *before* the early
    return.

    The replacement provider is installed by committing the store and notifying directly — the
    two steps `Context.set`'s own callback takes — because two fibers cannot both claim `DB` at
    one realm (O-Insert's premise) and the window is one event-loop turn wide.
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    other = row(runtime.root.use(_inert, Probe(name="other", log=log)))
    await quiesce(runtime)

    reader = row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
    await asyncio.sleep(0)
    assert tag(reader) is FiberState.LOADING
    first = reader.target
    assert first == frozendict({DB: source.uid})

    # The environment moves while the reload task is queued: `DB` now comes from another
    # ACTIVE fiber, so the live target is non-⊥ and different from the one decided on.
    realm = DB.own_realm
    runtime.commit(runtime.store | {realm: Impl(DB, "db", other, other.ctx)})
    refreshed = runtime.notify(runtime.root, frozenset({DB}))
    assert reader in refreshed
    assert reader.target == frozendict({DB: other.uid})
    assert reader.inertia is not None  # recorded, not re-spawned (Line 5)

    await quiesce(runtime)

    assert tag(reader) is FiberState.ACTIVE
    assert reader.target == frozendict({DB: other.uid})
    assert log.count("reader:apply:db") == 1  # the abandoned reload never ran `apply`
    # The early return's own content, and the one field that shows it (§10.6): no L-Begin was
    # taken, so there was no episode to tear down and Line 27's reset never ran. Without the
    # `live != target` disjunct of the guard, `apply` still does not run — `execute`'s entry
    # guard is already false — but the vacuous episode reaches `unload`, which resets the
    # accumulator and bumps the epoch. Every other assertion above holds either way.
    assert reader.dispose.epoch == 0


# --- Definition 52: the retire closure writes `τ` -----------------------------------------


async def test_retired_child_does_not_reactivate(runtime: Runtime, log: list[str]) -> None:
    """Definition 52 and paper lines 2956-2957: the `use` inverse writes `τ`, so a retired
    child does not reactivate when its declared keys are still — or again — provided.

    Algorithm 4 Lines 5-6 write only `fiber.target`, which the paper's own gloss explains as a
    shortcut: the ⊥ is the *consequence* of `τ`. Taking it literally lets the next `notify`
    recompute `target_view(retired=False, …)` and reactivate a child whose creator is gone, and
    leaves O-Remove's `τ_n = ⊤` premise unable ever to hold.
    """
    probe = Probe(name="parent", log=log)
    row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    parent = row(runtime.root.use(_parent_of_reader, probe))
    await quiesce(runtime)
    child = row(probe.cells["child"])
    assert tag(child) is FiberState.ACTIVE

    parent.retire()
    await quiesce(runtime)
    assert child.retired is True
    assert tag(child) is FiberState.INACTIVE
    applications = log.count("parent/child:apply:db")

    # `DB` is still bound by an ACTIVE provider, so the child's keys are available again.
    runtime.notify(runtime.root, frozenset({DB}))
    runtime.refresh(child)
    await quiesce(runtime)

    assert tag(child) is FiberState.INACTIVE
    assert goal(child) is NoTarget
    assert log.count("parent/child:apply:db") == applications


async def test_retire_does_not_double_unload(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 4 Lines 5-6: retiring a parent while the child is **already mid-unload**
    applies the child's accumulator once, and `fiber.inertia` is never overwritten.

    Taken literally those lines write `fiber.target ← ⊥` and call `unload(fiber)` directly, with
    no counterpart of Line 5 — which in asyncio spawns a second concurrent unload for a fiber
    already mid-transition and applies its inverses twice ("firing twice would apply an inverse
    at a state no application of the effect produced", paper line 3096). The closure is
    `retired = True; divert(fiber, ⊥)` instead, so the inertia check is shared.
    """
    gate = asyncio.Event()
    probe = Probe(name="parent", log=log)
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    parent = row(runtime.root.use(_gated_parent, probe))
    await quiesce(runtime)
    child = row(probe.cells["child"])

    source.retire()  # the child's declared key leaves `σ_γ`
    async with asyncio.timeout(PATIENCE):
        while tag(child) is not FiberState.UNLOADING:
            await asyncio.sleep(0)
    mid_unload = child.inertia
    assert mid_unload is not None

    parent.retire()  # the parent's accumulator will run the child's O-Retire closure
    assert child.inertia is mid_unload  # no second task, no orphaned handle

    gate.set()
    await quiesce(runtime)

    assert child.retired is True
    assert tag(child) is FiberState.INACTIVE
    assert log.count("parent/child:release:begin") == 1
    assert log.count("parent/child:release:end") == 1


async def test_a_background_effect_cannot_wedge_the_unload(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5 Line 26 ends even when an armed effect's step never does (Theorem 73(2)).

    §1.10c's canonical plugin shape — "yield the inverse, then loop until cancelled" — is a
    step that by construction never finishes, and Algorithm 1 Line 15 awaits exactly that step.
    Unbounded, it made this fiber's unload hang for ever at Line 26: the fiber stayed
    UNLOADING, `settle()` never returned, `remove` refused the row, and the inverses *behind*
    the watcher's handle in the one LIFO chain — the plugin's own release and `ctx.set`'s
    withdrawal — never ran, so `DB` stayed in the store with nothing able to take it out. Only
    `shutdown`'s cancel-after-grace recovered it, which is the §2.9 claim "a bad inverse cannot
    strand the inverses behind it" falsified at a reachable state.

    The whole teardown is asserted, not just that it returned: every inverse ran, LIFO, and the
    store is empty. And the abandonment is *reported* — `EffectAbandoned` inside the
    `RecoveryFailed` group `lifo` builds, recorded as the fiber's `"recovery"` outcome, which is
    the same channel §2.9 gives a raising inverse.

    It takes about `engine.DISPOSE_GRACE` to run, which is the bound being asserted; there is no
    sleep in it.
    """
    fiber = row(runtime.root.use(_watching_source, Probe(name="plug", log=log)))
    # `settle()` alone, never `quiesce`: `idle()` enumerates every owned task and this fiber's
    # watcher never finishes, which is §1.10c's whole reason for counting only transitions.
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()
        while tag(fiber) is not FiberState.ACTIVE:
            await asyncio.sleep(0)
            await runtime.settle()
    assert tag(fiber) is FiberState.ACTIVE
    # The watcher first: `ctx.effect` runs its callback inside the call, up to the first await,
    # so the step that armed it goes on only afterwards.
    assert log == ["plug:watch:up", "plug:apply"]
    assert len(runtime.store) == 1

    fiber.retire()
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert tag(fiber) is FiberState.INACTIVE
    assert fiber.inertia is None
    assert dict(runtime.store) == {}
    # Creation-order LIFO over the one chain: the watcher was armed after the `set`, so its
    # disposal runs first and the withdrawal last. The plugin's own release is yielded by the
    # last step of `apply`, so it is newest of the three.
    assert log == ["plug:watch:up", "plug:apply", "plug:release", "plug:watch:down"]
    assert isinstance(fiber.outcome, RecoveryFailed)
    assert [type(member) for member in fiber.outcome.exceptions] == [EffectAbandoned]
    assert is_quiet(runtime)
    runtime.remove(fiber)  # O-Remove's premises hold: θ = Inactive and dom(σ) = ∅


def test_a_failed_spawn_leaves_divert_having_written_nothing() -> None:
    """Lines 6-11 are all-or-nothing: no tag is written unless the task exists (§2.5a L4).

    `Fiber.retire()` → `refresh` → `divert` → `spawn_transition` is synchronous and public, and
    `spawn_transition` reaches `asyncio.get_running_loop()`, which raises in any thread with no
    running loop. This test takes that route the plainest way there is: load the fiber under one
    `asyncio.run`, let that loop close, and retire from ordinary synchronous code.

    With the tag written ahead of the spawn, the `RuntimeError` left an ACTIVE fiber recorded
    as UNLOADING with `inertia = None` and no way back: `await fiber` spun on
    `asyncio.sleep(0)` for ever (unsettled with no handle), `refresh` answered "none" because
    the recomputed ⊥ equalled the recorded one, `remove` refused a non-INACTIVE row, and the
    binding and its inverse stayed in the store — while `settle()` still returned, because the
    quiescence count was never raised. So the host saw a quiescent runtime holding a corrupt
    row.

    What is asserted is the recovery that ordering buys: nothing was written, so the fiber is
    still exactly where it was, and in a **fresh loop** a plain `refresh` takes the transition
    the failed one did not — `retired` is ⊤ and the recorded target is still the stale non-⊥
    one, so `decide_refresh` answers "unload" — and the inverse finally runs.

    It is a synchronous test because "no running loop in this thread" is the precondition; an
    `async def` body has one by construction.
    """
    runtime = Runtime()
    log: list[str] = []
    holder: dict[str, Fiber] = {}

    async def bring_up() -> None:
        fiber = row(runtime.root.use(_db_source, Probe(name="src", log=log)))
        await quiesce(runtime)
        assert tag(fiber) is FiberState.ACTIVE
        holder["fiber"] = fiber

    asyncio.run(bring_up())  # the loop this fiber was loaded under is now closed
    fiber = holder["fiber"]
    recorded = goal(fiber)
    assert recorded is not NoTarget

    with pytest.raises(RuntimeError):
        fiber.retire()

    # `retired` is O-Retire's own write and precedes `refresh` by design; everything Algorithm
    # 5 Lines 4-11 owns is untouched.
    assert fiber.retired is True
    assert tag(fiber) is FiberState.ACTIVE
    assert fiber.inertia is None
    assert goal(fiber) == recorded
    assert len(runtime.store) == 1

    async def recover() -> None:
        async with asyncio.timeout(PATIENCE):
            await runtime.settle()
        runtime.refresh(fiber)  # the transition the failed spawn did not take
        async with asyncio.timeout(PATIENCE):
            await fiber
        assert tag(fiber) is FiberState.INACTIVE
        assert fiber.inertia is None
        assert dict(runtime.store) == {}
        assert "src:release" in log
        runtime.remove(fiber)  # O-Remove's premises now hold
        assert fiber not in runtime.rows()

    asyncio.run(recover())


def test_a_failed_spawn_writes_nothing_on_the_load_branch_either() -> None:
    """§9.4's "in each branch", for the branch its first pin cannot reach (§10.5).

    `test_a_failed_spawn_leaves_divert_having_written_nothing` takes the `"unload"` route —
    `Fiber.retire()` → `divert(…, ⊥)` — so Lines 6-8's own ordering was unverified, and
    reverting it (target, tag and inertia written ahead of `spawn_transition`) left the whole
    suite green. The route here is the other public synchronous one: publish a binding into the
    store from ordinary code with no running loop and `notify`, which is the two steps
    `Context.set`'s own callback takes, and `decide_refresh` answers `"load"` for the INACTIVE
    dependent.

    With the writes ahead of the spawn, the `RuntimeError` left an INACTIVE fiber tagged
    LOADING with `inertia = None` and a recorded target nothing was running against — `refresh`
    then answered `"none"` and the row was stuck for good. What is asserted is that the three
    fields are exactly as they were and that a plain `refresh` in a fresh loop still takes the
    transition.
    """
    runtime = Runtime()
    log: list[str] = []
    holder: dict[str, Fiber] = {}

    async def bring_up() -> None:
        other = row(runtime.root.use(_inert, Probe(name="other", log=log)))
        reader = row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
        await quiesce(runtime)
        assert tag(reader) is FiberState.INACTIVE  # nobody provides `DB`
        holder["other"] = other
        holder["reader"] = reader

    asyncio.run(bring_up())  # the loop these fibers were loaded under is now closed
    other, reader = holder["other"], holder["reader"]
    assert tag(other) is FiberState.ACTIVE
    before = (tag(reader), goal(reader), reader.inertia)

    runtime.commit(runtime.store | {DB.own_realm: Impl(DB, "db", other, other.ctx)})
    with pytest.raises(RuntimeError):
        runtime.notify(runtime.root, frozenset({DB}))  # → refresh → divert's "load" branch

    assert (tag(reader), goal(reader), reader.inertia) == before
    assert "reader:apply:db" not in log

    async def recover() -> None:
        runtime.refresh(reader)  # the transition the failed spawn did not take
        async with asyncio.timeout(PATIENCE):
            await reader
        assert tag(reader) is FiberState.ACTIVE
        assert goal(reader) == frozendict({DB: other.uid})
        assert log.count("reader:apply:db") == 1

    asyncio.run(recover())


# --- Algorithm 5 Lines 24-34: the drain, the recovery, and the two chains ------------------


async def test_unload_ordering(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5 Lines 25-28: drain → recover → reset → discard, in that order.

    Line 25's drain sits **ahead of the whole recovery** rather than inside one inverse,
    because `fiber.dispose` initiates a fiber's effects concurrently and "a wait placed within
    one of them would leave the rest unordered" (paper line 3296); Lines 27-28 happen after
    Line 26, so a teardown stage can still read `ctx[key]` (paper line 3288).
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    reader = row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)

    source.retire()
    await quiesce(runtime)

    assert log == ["source:install", "reader:apply:db", "reader:release:db", "source:release"]
    assert tag(reader) is FiberState.INACTIVE
    assert tag(source) is FiberState.INACTIVE

    # Observed from inside the provider's own inverse: the view was still committed and the
    # accumulator still held its chain, so Lines 27-28 ran after Line 26.
    committed, chain_length = source_probe.cells["at_release"]
    assert committed is not None
    assert chain_length > 0
    assert source.committed is None
    assert source.dispose.chain == ()


async def test_inertial_chaining(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5 Lines 22-23 and 33-34: reload chains into unload and unload into reload,
    with no settled tag in between.

    This is §4.4's inter-transition chaining: the transition in flight observes the new
    `fiber.target` at its own exit and chains there, rather than a second task being created
    (Line 5's inertia check). The `Watch` records every tag the fiber holds for a turn, so the
    claim is asserted on the sequence rather than on the endpoint.
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    await quiesce(runtime)
    assert tag(source) is FiberState.ACTIVE

    # Lines 22-23: the target goes to ⊥ while the load is mid-iteration, so the guard trips at
    # the next boundary and `reload` exits into UNLOADING without ever reaching ACTIVE.
    loading_gate = asyncio.Event()
    reader = row(runtime.root.use(_gated_reader, Probe(name="reader", log=log, gate=loading_gate)))
    watch_load = Watch(reader)
    async with asyncio.timeout(PATIENCE):
        while "reader:step1:db" not in log:
            await asyncio.sleep(0)
    await source_probe.cells["handle"]()  # withdraw `DB`: the reader's target becomes ⊥
    assert goal(reader) is NoTarget
    loading_gate.set()
    async with asyncio.timeout(PATIENCE):
        while tag(reader) is not FiberState.INACTIVE:
            await asyncio.sleep(0)
    await watch_load.close()
    assert FiberState.ACTIVE not in watch_load.seen
    assert watch_load.after(FiberState.UNLOADING)[:2] == [FiberState.UNLOADING, FiberState.INACTIVE]

    # Lines 33-34: the target returns while the teardown is mid-recovery, so `unload` chains
    # into a reload at its own exit and the fiber never reaches INACTIVE.
    unloading_gate = asyncio.Event()
    ctx = source_probe.cells["ctx"]
    handle = ctx.set(DB, "db")
    await quiesce(runtime)
    held = row(runtime.root.use(_gated_release, Probe(name="held", log=log, gate=unloading_gate)))
    await quiesce(runtime)
    assert tag(held) is FiberState.ACTIVE

    watch_unload = Watch(held)
    waiter = asyncio.create_task(_await_settled(held))
    await handle()  # withdraw `DB` again: the held reader enters UNLOADING and blocks
    async with asyncio.timeout(PATIENCE):
        while "held:release:begin" not in log:
            await asyncio.sleep(0)
    assert tag(held) is FiberState.UNLOADING
    ctx.set(DB, "db-again")  # the target returns while the recovery is in flight
    async with asyncio.timeout(PATIENCE):
        while goal(held) is NoTarget:
            await asyncio.sleep(0)
    unloading_gate.set()
    await quiesce(runtime)
    await watch_unload.close()

    assert tag(held) is FiberState.ACTIVE
    chained = watch_unload.after(FiberState.UNLOADING)
    assert chained[:2] == [FiberState.UNLOADING, FiberState.LOADING]
    assert FiberState.INACTIVE not in chained
    assert log.count("held:apply") == 2

    # `Fiber.__await__` follows that chain rather than returning at the handle it first saw:
    # a dependent that chains unload→reload replaces `fiber.inertia` (Line 34), and a waiter
    # that returned mid-reload would let the provider's inverses run underneath it.
    assert await waiter == (FiberState.ACTIVE, True)


async def _await_settled(fiber: Fiber, /) -> tuple[FiberState, bool]:
    """`await fiber`, reporting the tag and the handle it saw on return."""
    settled_fiber = await fiber
    return settled_fiber.state, settled_fiber.inertia is None


async def test_await_follows_the_chain(runtime: Runtime, log: list[str]) -> None:
    """`Fiber.__await__` returns only at a settled tag, chain or no chain.

    The companion of `test_inertial_chaining`'s last assertion, from the other side: a waiter
    that joins a fiber *mid-teardown* returns at INACTIVE with no handle, so the loop's exit
    condition is "no transition in flight", not "the first handle finished". The waiter is
    started while the fiber is UNLOADING, because `__await__` on an already-settled fiber
    returns without suspending at all.
    """
    gate = asyncio.Event()
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    held = row(runtime.root.use(_gated_release, Probe(name="held", log=log, gate=gate)))
    await quiesce(runtime)

    source.retire()
    async with asyncio.timeout(PATIENCE):
        while "held:release:begin" not in log:
            await asyncio.sleep(0)
    assert tag(held) is FiberState.UNLOADING
    waiter = asyncio.create_task(_await_settled(held))
    await asyncio.sleep(0)
    assert not waiter.done()  # the transition is in flight, so the waiter is suspended

    gate.set()
    await quiesce(runtime)

    assert await waiter == (FiberState.INACTIVE, True)


async def test_unload_survives_a_failing_drain(runtime: Runtime, log: list[str]) -> None:
    """Theorem 73(2): a dependent whose transition **raises** still lets `unload` end.

    Line 25's drain is a `gather` over every notified dependent, and a bare one propagates the
    first exception a dependent's `__await__` raises — which would leave the recovery unrun, the
    bindings in the store, `state` at UNLOADING and `inertia` set for ever, so `quiet` would be
    false for ever and `settle()` would never return. The drain therefore passes
    `return_exceptions=True` and classifies what it collects: anything that is not a
    cancellation becomes a `"recovery"` outcome on the fiber that was draining.

    The dependent's failing transition is spawned through the public task factory and its state
    written through Definition 49's own public fields, because no catalogue component can make a
    *transition* raise: `engine.execute` returns an iteration's raise rather than propagating it.
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    reader = row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)

    async def boom() -> None:
        raise RuntimeError("the dependent's transition failed")

    reader.state = FiberState.LOADING
    reader.inertia = runtime.spawn_transition(boom())

    source.retire()
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert tag(source) is FiberState.INACTIVE
    assert source.inertia is None
    assert isinstance(source.outcome, RuntimeError)
    assert source.origin == "recovery"
    assert log.count("source:release") == 1

    # §1.10c: the failure reached `_failures` when the task finished, so it is retrieved rather
    # than becoming a never-retrieved exception, and `idle()` is where it reaches a caller.
    with pytest.raises(RuntimeError, match="the dependent's transition failed"):
        await runtime.idle()


async def test_unload_survives_a_cancelled_dependent(runtime: Runtime, log: list[str]) -> None:
    """Theorem 73(2) again, for the cancellation half: a cancelled dependent transition still
    lets the provider's `unload` reach a settled tag, and the cancellation is **not** an
    outcome (OD-6) — it is re-raised once the await-free `finally` has settled the fiber.
    """
    gate = asyncio.Event()
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    held = row(runtime.root.use(_gated_release, Probe(name="held", log=log, gate=gate)))
    await quiesce(runtime)

    source.retire()
    async with asyncio.timeout(PATIENCE):
        while "held:release:begin" not in log:
            await asyncio.sleep(0)
    in_flight = held.inertia
    assert in_flight is not None
    in_flight.cancel()

    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert tag(held) is FiberState.INACTIVE
    assert held.inertia is None
    assert held.outcome is None
    assert tag(source) is FiberState.INACTIVE
    assert source.inertia is None
    assert source.outcome is None
    assert "held:release:end" not in log  # the inverse was cancelled mid-await
    assert is_quiet(runtime)


async def test_a_cancelled_drain_still_runs_the_inverses(runtime: Runtime, log: list[str]) -> None:
    """§10.3: a `CancelledError` arriving while `unload` is in Line 25's drain **falls through
    to Line 26** instead of skipping it, and Line 27's reset waits for Line 26 to have run.

    Caught by the outer handler, the cancellation jumped straight to the `finally`, which reset
    the accumulator and bumped the epoch anyway: the fiber's whole inverse chain was discarded
    unrun — its `ctx.set` withdrawal included, so the binding stayed in the store for the life
    of the process — while the row read exactly like a clean teardown (INACTIVE, retired, chain
    empty, no outcome). Corollary 69 and OD-6 both fail at that state, and the documented
    public route to it is `Runtime.shutdown`'s cancel-after-grace at its default grace, whose
    own docstring promises the opposite ("that fiber still UNLOADING ... an honest report
    rather than a silent half-teardown").

    The cancellation is still the host's and is still re-raised (OD-6), which is what
    `pytest.raises` here asserts; what changed is that the recovery happens first.
    """
    gate = asyncio.Event()
    source = row(runtime.root.use(_db_source, Probe(name="src", log=log)))
    held = row(runtime.root.use(_gated_release, Probe(name="held", log=log, gate=gate)))
    await quiesce(runtime)
    assert dict(runtime.store) != {}

    source.retire()
    async with asyncio.timeout(PATIENCE):
        while "held:release:begin" not in log:  # the drain is waiting on this dependent
            await asyncio.sleep(0)
    draining = source.inertia
    assert draining is not None
    assert tag(source) is FiberState.UNLOADING
    assert "src:release" not in log  # Line 26 has not started

    draining.cancel()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(PATIENCE):
            await draining

    assert "src:release" in log  # Line 26 ran once the cancellation had been caught
    assert dict(runtime.store) == {}  # and with it the `ctx.set` withdrawal behind it
    assert tag(source) is FiberState.INACTIVE
    assert source.inertia is None
    assert source.outcome is None  # a cancellation is never an outcome (OD-6)
    assert source.dispose.chain == ()  # Line 27 ran, because Line 26 did

    gate.set()
    await quiesce(runtime)
    assert tag(held) is FiberState.INACTIVE
    assert is_quiet(runtime)


async def test_cancellation_is_not_an_outcome(runtime: Runtime, log: list[str]) -> None:
    """OD-6: a cancelled `reload` writes no outcome, so the fiber is not permanently
    un-re-enterable; with its target unchanged the unload chains straight back into a reload.
    """
    gate = asyncio.Event()
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    reader = row(runtime.root.use(_gated_reader, Probe(name="reader", log=log, gate=gate)))
    async with asyncio.timeout(PATIENCE):
        while "reader:step1:db" not in log:
            await asyncio.sleep(0)

    in_flight = reader.inertia
    assert in_flight is not None
    in_flight.cancel()
    gate.set()
    await quiesce(runtime)

    assert reader.outcome is None
    assert reader.origin == "none"
    assert tag(reader) is FiberState.ACTIVE
    assert tag(source) is FiberState.ACTIVE
    assert log.count("reader:step1:db") == 2  # the cancelled episode was reverted and redone
    assert log.count("reader:release") == 1


# --- §4.4 Failure --------------------------------------------------------------------------


async def test_failure(runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory) -> None:
    """§4.4 Failure: the fiber settles INACTIVE carrying the error, having installed nothing,
    with its siblings untouched and no retry against an unchanged environment.

    Per R-G that settled tag is `INACTIVE` with the error in `outcome` — not a fifth state tag,
    which would make a failed fiber unremovable and so make the revision composite, failure's
    only exit, unreachable. The error's origin is `"iteration"`, which is what withholds
    re-entry (paper line 2910 is specific: "an **effect function** that raised").
    """
    failing = named(FAILING, "raises_on_second_iteration")
    sibling = named(CONFLUENT, "provide_db")
    fiber = row(runtime.root.use(failing, toy_config("boom")))
    other = row(runtime.root.use(sibling, toy_config("sibling")))
    await quiesce(runtime)

    assert tag(fiber) is FiberState.INACTIVE
    assert fiber.failed is True
    assert fiber.origin == "iteration"
    assert isinstance(fiber.outcome, RuntimeError)
    assert ledger.live("boom") == 0  # Corollary 69 along the Failure route
    assert not provided(runtime.store, fiber.uid)
    assert tag(other) is FiberState.ACTIVE  # siblings keep running (paper lines 2911-2912)
    assert ledger.live("sibling") == 1
    assert is_quiet(runtime)  # §4.4: `quiet` admits a failed fiber whatever its target view

    applications = ledger.acquired["boom"]
    runtime.notify(runtime.root, frozenset({DB}))
    runtime.refresh(fiber)
    await quiesce(runtime)

    assert tag(fiber) is FiberState.INACTIVE
    assert ledger.acquired["boom"] == applications  # no retry


async def test_a_failed_fiber_keeps_recording_its_target(runtime: Runtime, log: list[str]) -> None:
    """R-H and §2.5a L4: Line 4's write is **unconditional** once Line 3's guard passes, so a
    failed fiber keeps recording what it would be running against — and spawns nothing.

    Three claims this unit owns meet here, and only a fiber that fails *while its declared key
    has an ACTIVE provider* can witness any of them. **R-H**: the target is not pinned at ⊥
    against every later notification, which is what gives §4.4's "`quiet` admits a failed fiber
    whatever its target view" (paper line 2911) its content — the fiber below settles INACTIVE
    holding a non-⊥ target and is quiet there. **§2.5a L4**: the recomputation still happens, in
    both directions, as the provider goes and comes back. And **`decide_refresh`'s collapse of
    the `"unload"` branch**: the environment going away must *record* ⊥ rather than mark an
    INACTIVE fiber UNLOADING, which would be an L-Leave out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` that no rule permits.
    `Accumulator.reset`'s epoch is what makes that last one checkable: Line 27 is the one write
    that closes an episode, so a transition that ran at all moved it.

    The last claim is also the **tripwire** that ruled out the rejected fix for the armed-effect
    hole `test_armed_effect_raise_tears_the_fiber_down` describes: letting `decide_refresh`'s
    `failed` suppress the `"load"` branch alone would send this fiber — INACTIVE, holding
    nothing, its provider gone — into an UNLOADING that drains and reverts nothing, and the
    epoch assertion below turns red. The fix taken at the wave-5 integration is instead
    `Context._failed`'s write order, which leaves this test green.
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    fiber = row(runtime.root.use(_failing_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)

    assert tag(fiber) is FiberState.INACTIVE
    assert fiber.origin == "iteration"
    assert isinstance(fiber.outcome, RuntimeError)
    assert log.count("reader:release") == 1  # Corollary 69: the completed step was reverted
    assert goal(fiber) == frozendict({DB: source.uid})  # R-H: still recomputed, not pinned at ⊥
    assert is_quiet(runtime)
    closed = fiber.dispose.epoch
    assert closed == 1  # the failing episode, and no other

    # The environment goes away: Line 4 records ⊥ and Line 5 spawns nothing — no vacuous
    # UNLOADING out of INACTIVE, which the epoch is the deterministic witness for.
    await source_probe.cells["handle"]()
    await quiesce(runtime)

    assert goal(fiber) is NoTarget
    assert tag(fiber) is FiberState.INACTIVE
    assert fiber.dispose.epoch == closed
    assert is_quiet(runtime)

    # And it comes back: the target is recomputed again, still with no re-entry (paper line
    # 2910 — an iteration's raise is not retried against an environment that returned).
    source_probe.cells["ctx"].set(DB, "db-again")
    await quiesce(runtime)

    assert goal(fiber) == frozendict({DB: source.uid})
    assert tag(fiber) is FiberState.INACTIVE
    assert log.count("reader:apply:db") == 1
    assert fiber.dispose.epoch == closed
    assert is_quiet(runtime)


async def test_armed_effect_raise_fails_the_fiber(runtime: Runtime, log: list[str]) -> None:
    """§2.1: a raise from an armed `ctx.effect` callback reaches §4.4's Failure route **at the
    raise**, not at disposal.

    Without it a plugin whose `ctx.effect(start_server)` raised `ConnectionRefused` would read
    as healthy and the error would surface at teardown, mislabelled as a recovery failure.

    What this test pins is §4.1's own claim — the fiber **carries the outcome** at the raise and
    `inspection` can show it — plus the withholding of re-entry. That the raise also *tears the
    fiber down* is `test_armed_effect_raise_tears_the_fiber_down`, which was a strict xfail here
    until the wave-5 integration fixed `Context._failed`'s write order (the divert now precedes
    the `origin` write, so `decide_refresh` sees `failed=False` and Algorithm 5 Lines 9-11 are
    reachable for a raise that lands after the fiber is ACTIVE).
    """
    fiber = row(runtime.root.use(_effect_raiser, Probe(name="raiser", log=log)))
    await quiesce(runtime)

    assert "raiser:apply" in log  # the fiber's own load completed
    assert "raiser:effect:raise" in log
    assert fiber.failed is True
    assert fiber.origin == "iteration"
    assert isinstance(fiber.outcome, RuntimeError)
    assert goal(fiber) is NoTarget  # diverted to ⊥ at the raise, not at disposal

    applications = log.count("raiser:apply")
    runtime.refresh(fiber)
    await quiesce(runtime)
    assert log.count("raiser:apply") == applications  # an iteration failure withholds re-entry


async def test_armed_effect_raise_tears_the_fiber_down(runtime: Runtime, log: list[str]) -> None:
    """§4.4 Failure: a raise from an armed effect settles the fiber INACTIVE, having installed
    nothing, and leaves the composition `quiet`.

    The raise here lands **after** the fiber's own load has finished, which is the case
    `decide_refresh`'s "a failed fiber is already INACTIVE holding nothing (Corollary 69)"
    argument does not cover — and which was a strict xfail until the wave-5 integration: with
    `Context._failed` writing `origin = "iteration"` *before* its divert, `decide_refresh` saw
    `failed=True`, collapsed the `"unload"` branch to `"record"`, and left the fiber ACTIVE
    holding ⊥ for ever — permanently ¬`quiet` with no lifecycle rule applicable, i.e. Theorem
    73(1) falsified at a reachable state. The fix is the write order in `Context._failed`
    (§2.1), **not** letting `failed` suppress the `"load"` branch alone: that reading would send
    an already-INACTIVE failed fiber whose provider has gone into an UNLOADING that drains and
    reverts nothing, an L-Leave out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` no rule permits, which
    `test_a_failed_fiber_keeps_recording_its_target`'s epoch assertions are the tripwire for.
    """
    fiber = row(runtime.root.use(_effect_raiser, Probe(name="raiser", log=log)))
    await quiesce(runtime)

    assert tag(fiber) is FiberState.INACTIVE
    assert log.count("raiser:release") == 1  # the completed iteration's inverse ran
    assert is_quiet(runtime)


async def test_access_error_is_a_failure(runtime: Runtime, log: list[str]) -> None:
    """§2.6: an `UndeclaredAccess` raised inside `apply` routes through §4.4's Failure path.

    `ctx[key]` is called from inside a running iteration, so from `execute`'s point of view the
    refusal is indistinguishable from any other raise. The alternative — letting it crash the
    process as a programmer error — would make one component's authoring mistake fatal to every
    sibling, which paper line 2912 is explicit about not wanting.

    The row §4.1 assigns this test also asks that the failure appear in the trace as an
    `L-Divert-Fail` step. There is no observation stream to read it from (X-2 was not accepted
    and `Runtime` emits no events), so that half is reported rather than asserted here.
    """
    bad = row(runtime.root.use(_undeclared_reader, Probe(name="bad", log=log)))
    good = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    await quiesce(runtime)

    assert tag(bad) is FiberState.INACTIVE
    assert isinstance(bad.outcome, UndeclaredAccess)
    assert bad.origin == "iteration"
    assert tag(good) is FiberState.ACTIVE
    assert is_quiet(runtime)


async def test_undeclared_access_names_the_fiber_that_made_it(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 6 Line 6 is reached at the root, but the access refused is the accessor's: the
    error names the component whose `inject` wants the key, not the root marker."""

    @component(name="leaf")
    async def leaf(ctx: Any, probe: Probe) -> AsyncIterator[Inverse]:
        ctx[DB]
        yield lambda: None

    @component(name="parent")
    async def parent(ctx: Any, probe: Probe) -> AsyncIterator[Inverse]:
        probe.cells["child"] = ctx.use(leaf, Probe(name="nested", log=probe.log))
        yield lambda: None

    probe = Probe(name="parent", log=log)
    top = row(runtime.root.use(leaf, Probe(name="top", log=log)))
    runtime.root.use(parent, probe)
    await quiesce(runtime)

    for fiber in (top, row(probe.cells["child"])):
        assert isinstance(fiber.outcome, UndeclaredAccess)
        assert fiber.outcome.fiber is fiber
        assert f"#{fiber.uid} ('leaf') read 'db'" in str(fiber.outcome)


class _Union:
    """`(ℳ_k, ⊕_k, ε_k)` for a set of restrictions: nothing merged on is ever dropped."""

    empty: frozenset[str] = frozenset()

    def merge(self, left: frozenset[str], right: frozenset[str], /) -> frozenset[str]:
        return left | right


def _guarded() -> Key[str, frozenset[str]]:
    """A key whose access function renders the restrictions it is read under."""
    return Key("guarded", metadata=_Union(), view=lambda value, rules: f"{value}{sorted(rules)}")


async def test_an_equal_named_key_cannot_escape_interception(runtime: Runtime, log: list[str]) -> None:
    """Definition 27: `σ(k)(d(k) ⊕_k ι(k))`, where `k` fixes `σ(k)` and `⊕_k`. The accessor
    names the key; a `Key` of its own with that name, declaring no `view` and no `Monoid`,
    chooses neither."""
    guarded = _guarded()
    plain: Key[str, frozenset[str]] = Key("guarded")

    @component(provide=(guarded,), name="provider")
    async def provider(ctx: Any, probe: Probe) -> AsyncIterator[Inverse]:
        ctx.set(guarded, "value")
        yield lambda: None

    @component(inject={guarded: frozenset({"declared"})}, name="reader")
    async def reader(ctx: Any, probe: Probe) -> AsyncIterator[Inverse]:
        held = ctx.intercept(guarded, frozenset({"outer"}))
        probe.cells["subscript"] = held[plain]
        probe.cells["merged"] = held.intercept(plain, frozenset({"mine"}))[plain]
        realm = ctx.realms(frozenset({guarded}))[guarded]
        probe.cells["get"] = held.isolate(plain, realm).get(plain)
        yield lambda: None

    probe = Probe(name="reader", log=log)
    runtime.root.use(provider, Probe(name="provider", log=log))
    fiber = row(runtime.root.use(reader, probe))
    await quiesce(runtime)

    assert fiber.outcome is None
    assert probe.cells["subscript"] == "value['declared', 'outer']"
    assert probe.cells["merged"] == "value['declared', 'mine', 'outer']"
    assert probe.cells["get"] == "value['declared', 'outer']"


async def test_recovery_failure_does_not_withhold_re_entry(runtime: Runtime, log: list[str]) -> None:
    """§2.5 correction 1: `decide_refresh`'s `failed` is `origin == "iteration"`, never
    `outcome is not None`.

    A `RecoveryFailed` raised by an *inverse* is a case the paper is silent on, and conflating
    it with an iteration's raise would withhold re-entry for ever from a fiber whose
    environment is healthy — a permanently dead fiber with nothing wrong with it. No
    decision-level test can catch the slip, because `decisions` is handed the flag.
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_db_source, source_probe))
    reader = row(runtime.root.use(_bad_release, Probe(name="reader", log=log)))
    await quiesce(runtime)
    assert tag(reader) is FiberState.ACTIVE

    handle = source_probe.cells["handle"]
    await handle()  # withdraw `DB`: the reader unloads and its inverse raises
    await quiesce(runtime)

    assert tag(reader) is FiberState.INACTIVE
    assert reader.outcome is not None
    assert reader.origin == "recovery"

    source_probe.cells["ctx"].set(DB, "db-again")  # the target returns
    await quiesce(runtime)

    assert tag(reader) is FiberState.ACTIVE
    assert log.count("reader:apply") == 2
    assert tag(source) is FiberState.ACTIVE


@written(inject=(DB,), name="second_raiser")
async def _second_raiser(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A consumer with a bad inverse whose second load raises."""
    config.log.append(f"{config.name}:apply")

    def release() -> None:
        raise RuntimeError(f"{config.name}'s inverse refused to release")

    yield release
    if 1 < config.log.count(f"{config.name}:apply") < 20:
        raise ValueError(f"{config.name} cannot load twice")


async def test_a_raise_after_a_recovery_failure_still_withholds_re_entry(
    runtime: Runtime, log: list[str]
) -> None:
    """§4.4: "L-Begin is read as requiring an error-free fiber". An earlier inverse's failure is
    carried as the outcome already, and the raise of a later load must still be recorded as an
    iteration's, or the fiber loads and raises for ever at an unchanged target."""
    source_probe = Probe(name="source", log=log)
    row(runtime.root.use(_db_source, source_probe))
    reader = row(runtime.root.use(_second_raiser, Probe(name="reader", log=log)))
    await quiesce(runtime)

    await source_probe.cells["handle"]()
    await quiesce(runtime)
    assert reader.origin == "recovery"
    source_probe.cells["ctx"].set(DB, "db-again")
    await quiesce(runtime)

    assert log.count("reader:apply") == 2
    assert tag(reader) is FiberState.INACTIVE
    assert isinstance(reader.outcome, ValueError)
    assert Inspection(runtime).fibers()[-1].label == "FAILED (iteration)"
    assert is_quiet(runtime)


@written(inject=(DB,), name="cancelled_future")
async def _cancelled_future(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A load that awaits a future somebody else cancelled."""
    config.log.append(f"{config.name}:apply")
    yield lambda: config.log.append(f"{config.name}:release")
    if config.log.count(f"{config.name}:apply") < 20:
        abandoned = asyncio.get_running_loop().create_future()
        abandoned.cancel()
        await abandoned


@written(inject=(DB,), name="cancelled_child")
async def _cancelled_child(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A load that cancels a task of its own and awaits it."""
    config.log.append(f"{config.name}:apply")
    yield lambda: config.log.append(f"{config.name}:release")
    if config.log.count(f"{config.name}:apply") < 20:
        task = asyncio.create_task(asyncio.sleep(PATIENCE))
        task.cancel()
        await task


@written(inject=(DB,), name="cancelled_step")
async def _cancelled_step(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A component whose armed effect awaits a future somebody else cancelled."""
    config.log.append(f"{config.name}:apply")

    async def connect() -> Inverse | None:
        assert config.gate is not None
        await config.gate.wait()
        abandoned = asyncio.get_running_loop().create_future()
        abandoned.cancel()
        await abandoned
        return None

    ctx.effect(connect)
    yield lambda: config.log.append(f"{config.name}:release")


@pytest.mark.parametrize("stray", [_cancelled_future, _cancelled_child, _cancelled_step])
async def test_a_cancelled_error_of_the_components_own_is_a_failure(
    runtime: Runtime, log: list[str], stray: Component[Probe]
) -> None:
    """§4.4: a raise is not retried against an unchanged environment. Nothing cancelled the
    transition, so this `CancelledError` is the component's raise and not the host's."""
    gate = asyncio.Event()
    row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    fiber = row(runtime.root.use(stray, Probe(name="stray", log=log, gate=gate)))
    async with asyncio.timeout(PATIENCE):
        while "stray:apply" not in log:
            await asyncio.sleep(0)
    for _ in range(20):
        await asyncio.sleep(0)
    gate.set()
    with contextlib.suppress(StrayCancellation):
        await quiesce(runtime)  # `idle()` re-raises what an armed step raised, as it does any
    await quiesce(runtime)

    assert log.count("stray:apply") == 1
    assert log.count("stray:release") == 1
    assert tag(fiber) is FiberState.INACTIVE
    assert fiber.origin == "iteration"
    assert isinstance(fiber.outcome, StrayCancellation)
    assert isinstance(fiber.outcome.__cause__, asyncio.CancelledError)
    assert is_quiet(runtime)


@written(inject=(DB,), name="watching")
async def _watching(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """An armed effect that waits on a task which a newer inverse of the same fiber cancels."""
    config.log.append(f"{config.name}:apply")
    task = asyncio.create_task(asyncio.sleep(PATIENCE))

    async def watch() -> Inverse | None:
        await task
        return None

    def stop() -> None:
        task.cancel()

    ctx.effect(watch)
    yield stop


async def test_an_effect_step_ended_by_the_teardown_is_not_a_failure(
    runtime: Runtime, log: list[str]
) -> None:
    """The fiber's own inverse cancels what the step waits on: that is the teardown, so the
    fiber loads again when its dependency returns."""
    source_probe = Probe(name="source", log=log)
    row(runtime.root.use(_db_source, source_probe))
    fiber = row(runtime.root.use(_watching, Probe(name="watching", log=log)))
    async with asyncio.timeout(PATIENCE):
        while tag(fiber) is not FiberState.ACTIVE:
            await asyncio.sleep(0)

    await source_probe.cells["handle"]()
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()
    await runtime.idle()  # nothing failed, so nothing is reported
    source_probe.cells["ctx"].set(DB, "db-again")
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert fiber.outcome is None
    assert tag(fiber) is FiberState.ACTIVE
    assert log.count("watching:apply") == 2
    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown()


@written(inject=(DB,), name="early_raiser")
async def _early_raiser(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A load whose armed effect raises while the load itself still has a step to take."""

    def explode() -> Inverse | None:
        raise RuntimeError(f"{config.name}'s effect could not start")

    config.log.append(f"{config.name}:apply")
    ctx.effect(explode)
    assert config.gate is not None
    await config.gate.wait()
    yield lambda: config.log.append(f"{config.name}:release")


async def test_a_failed_load_stays_failed_when_its_target_returns(runtime: Runtime, log: list[str]) -> None:
    """§4.4: the raise exits `Reloading` by way of `Unloading`, whatever the target view does
    meanwhile. A load that went ACTIVE carrying an iteration's error could never be left."""
    gate = asyncio.Event()
    source_probe = Probe(name="source", log=log)
    row(runtime.root.use(_db_source, source_probe))
    fiber = row(runtime.root.use(_early_raiser, Probe(name="early", log=log, gate=gate)))
    async with asyncio.timeout(PATIENCE):
        while not fiber.failed:
            await asyncio.sleep(0)
    assert tag(fiber) is FiberState.LOADING

    withdrawn = asyncio.ensure_future(source_probe.cells["handle"]())
    await asyncio.sleep(0)
    await withdrawn
    source_probe.cells["ctx"].set(DB, "db-again")
    gate.set()
    await quiesce(runtime)

    assert tag(fiber) is FiberState.INACTIVE
    assert fiber.origin == "iteration"
    assert log.count("early:apply") == 1
    assert log.count("early:release") == 1
    assert fiber.dispose.chain == ()
    assert is_quiet(runtime)


@written(name="step_child")
def _step_child(ctx: Any, config: Probe) -> Inverse:
    """What `_connector`'s step instantiates."""
    return lambda: None


@written(inject=(DB,), provide=(CACHE,), name="connector")
async def _connector(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """A provider whose armed effect is still connecting when it registers what it got."""
    config.log.append(f"{config.name}:apply")
    episode = config.log.count(f"{config.name}:apply")

    async def connect() -> AsyncIterator[Inverse | None]:
        reached = ctx[DB]
        config.log.append(f"connect:{episode}")
        assert config.gate is not None
        await config.gate.wait()
        ctx.set(CACHE, f"conn-{reached}")
        ctx.effect(lambda: lambda: config.log.append(f"nested:{episode}"))
        config.cells[f"child:{episode}"] = ctx.use(_step_child, config)
        yield lambda: config.log.append(f"close:{episode}")

    ctx.effect(connect)
    yield None


async def test_a_step_in_flight_at_teardown_may_still_register(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 1 Lines 13-16: dispose waits for the step in flight and reverts what it did. A
    `ctx.set`, `ctx.effect` or `ctx.use` of that step is part of it, so an ordinary dependency
    change must neither fail the fiber nor leave any of it standing."""
    gate = asyncio.Event()
    source_probe = Probe(name="source", log=log)
    row(runtime.root.use(_db_source, source_probe))
    cells_of_svc: dict[str, Any] = {}
    fiber = row(runtime.root.use(_connector, Probe(name="svc", log=log, gate=gate, cells=cells_of_svc)))
    cells: dict[str, Any] = {}

    @written(inject=(CACHE,), name="cache_reader")
    async def reader(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
        cells["read"] = ctx[CACHE]
        yield None

    dependent = row(runtime.root.use(reader, Probe(name="reader", log=log)))
    async with asyncio.timeout(PATIENCE):
        while "connect:1" not in log:
            await asyncio.sleep(0)

    withdrawn = asyncio.ensure_future(source_probe.cells["handle"]())
    async with asyncio.timeout(PATIENCE):
        while tag(fiber) is not FiberState.UNLOADING:
            await asyncio.sleep(0)
        gate.set()
        await withdrawn
    await quiesce(runtime)

    assert fiber.outcome is None
    assert tag(fiber) is FiberState.INACTIVE
    assert log.index("nested:1") < log.index("close:1")
    assert CACHE not in {impl.key for impl in runtime.store.values()}
    first_child = cells_of_svc["child:1"]
    assert first_child.retired or first_child not in runtime.rows()  # nothing of it is left

    source_probe.cells["ctx"].set(DB, "db-again")
    await quiesce(runtime)

    assert fiber.outcome is None
    assert tag(fiber) is FiberState.ACTIVE
    assert tag(dependent) is FiberState.ACTIVE
    assert cells["read"] == "conn-db-again"
    live = [held for held in runtime.rows() if held.name == "step_child" and not held.retired]
    assert len(live) == 1


@written(name="cancel_and_await")
async def _cancel_and_await(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """The ordinary asyncio slip: an inverse that cancels its task and awaits it, run ahead of
    an older inverse that raises."""

    def refuse() -> None:
        config.log.append(f"{config.name}:refuse")
        raise ValueError(f"{config.name}'s older inverse refused")

    task = asyncio.create_task(asyncio.sleep(PATIENCE))

    async def stop() -> None:
        task.cancel()
        await task

    yield refuse
    yield stop


@written(name="cancel_and_await_effect")
async def _cancel_and_await_effect(ctx: Any, config: Probe) -> AsyncIterator[Inverse | None]:
    """`_cancel_and_await`'s two inverses behind a `ctx.effect` handle."""
    config.cells["handle"] = ctx.effect(lambda: _cancel_and_await.apply(ctx, config=config))
    yield None


def _raised(failure: BaseException) -> list[type[BaseException]]:
    """The types a recovery reported, through every nested group."""
    if isinstance(failure, BaseExceptionGroup):
        return [kind for inner in failure.exceptions for kind in _raised(inner)]
    return [type(failure)]


@pytest.mark.parametrize("unwinding", [_cancel_and_await, _cancel_and_await_effect])
async def test_an_inverses_own_cancelled_error_hides_no_failure(
    runtime: Runtime, log: list[str], unwinding: Component[Probe]
) -> None:
    """§4.4: the failure is carried as an outcome on the fiber. Nothing cancelled the teardown,
    so the inverse's `CancelledError` is one more failure and not the host's cancellation."""
    fiber = row(runtime.root.use(unwinding, Probe(name="slip", log=log)))
    await quiesce(runtime)

    fiber.retire()
    await quiesce(runtime)

    assert "slip:refuse" in log
    assert tag(fiber) is FiberState.INACTIVE
    assert fiber.origin == "recovery"
    assert isinstance(fiber.outcome, RecoveryFailed)
    assert _raised(fiber.outcome) == [StrayCancellation, ValueError]


async def test_a_handle_reports_an_inverses_own_cancelled_error(runtime: Runtime, log: list[str]) -> None:
    """The caller of a dispose handle is told of the failure, and is not cancelled by it."""
    fiber = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    await quiesce(runtime)
    handle = fiber.ctx.effect(lambda: _cancel_and_await.apply(fiber.ctx, config=Probe(name="own", log=log)))

    with pytest.raises(RecoveryFailed) as reported:
        async with asyncio.timeout(PATIENCE):
            await handle()

    assert _raised(reported.value) == [StrayCancellation, ValueError]


async def test_shutdown_reports_a_root_inverses_own_cancelled_error(runtime: Runtime, log: list[str]) -> None:
    """The root's own inverses report to `idle()`, the same way a raising one does."""
    runtime.root.effect(lambda: _cancel_and_await.apply(runtime.root, config=Probe(name="slip", log=log)))

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown()
    with pytest.raises(RecoveryFailed) as reported:
        async with asyncio.timeout(PATIENCE):
            await runtime.idle()

    assert _raised(reported.value) == [StrayCancellation, ValueError]


async def test_sibling_survives_a_failure(runtime: Runtime, toy_config: ToyConfigFactory) -> None:
    """§1.10c: a failing transition leaves its siblings running, which a `TaskGroup` would not.

    The whole `FAILING` partition at once: the raising iteration settles INACTIVE with its
    error and every total component comes up around it. A `TaskGroup` anywhere in the lifecycle
    would cancel the siblings when one child raised, which §4.4 forbids outright.
    """
    fibers = {c.name: row(runtime.root.use(c, toy_config(c.name))) for c in FAILING}
    await quiesce(runtime)

    for component_name in (c.name for c in CONFLUENT):
        assert tag(fibers[component_name]) is FiberState.ACTIVE, component_name
        assert fibers[component_name].outcome is None, component_name
    assert tag(fibers["raises_on_second_iteration"]) is FiberState.INACTIVE
    assert fibers["raises_on_second_iteration"].failed is True
    assert tag(fibers["bad_inverse"]) is FiberState.ACTIVE  # its inverse only raises at unload


# --- the quiescence barrier ----------------------------------------------------------------


async def test_settle_counts_transitions_only(runtime: Runtime, log: list[str]) -> None:
    """§1.10c: the unit of quiescence is the fiber-level transition and nothing else.

    `settle()` returns with an armed `ctx.effect` iterator still mid-iteration, and
    `decisions.quiet` agrees with it — which it must, since `quiet` (eq. 49) reads fiber rows
    alone and can see no effect task. Counting every spawned task instead would mean the
    canonical plugin shape — yield the inverse, then loop until cancelled — never lets
    `settle()` return at all; counting only some lifecycle work would let it return while an
    iterator could still `ctx.set`. Store stability is therefore **not** guaranteed by
    `settle()`, and a suite that needs it awaits `idle()` as well.
    """
    gate = asyncio.Event()
    fiber = row(runtime.root.use(_effect_armer, Probe(name="armer", log=log, gate=gate)))
    async with asyncio.timeout(PATIENCE):
        while tag(fiber) is not FiberState.ACTIVE:
            await asyncio.sleep(0)

    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert tag(fiber) is FiberState.ACTIVE
    assert fiber.inertia is None
    assert is_quiet(runtime)
    assert "armer:effect:step1" in log
    assert "armer:effect:step2" not in log  # the iterator is still blocked mid-iteration

    gate.set()
    async with asyncio.timeout(PATIENCE):
        await runtime.idle()
    assert "armer:effect:step2" in log


async def test_settle_yields_so_the_barrier_poll_converges(runtime: Runtime, log: list[str]) -> None:
    """§11: `settle()` yields once before reading the count, so polling on it makes progress.

    §1.10c makes `settle()` the barrier every §4.3 property is stated at, which makes
    `while not quiet(): await settle()` the natural way for a host to wait for a composition it
    has only *issued*. With no yield ahead of the count test, a zero count made `settle()`
    await nothing at all: the poll ran forever without the event loop ever running the armed
    O-Insert task it was waiting for — the fiber stayed INACTIVE and unregistered, its `apply`
    never called — so the one idiom the docstring's own barrier claim invites wedged the loop
    rather than converging. Bounded here by a turn count rather than by a timeout, because the
    failure is a *busy* loop that never awaits anything a timeout could fire against.
    """
    fiber = row(runtime.root.use(_db_source, Probe(name="src", log=log)))
    turns = 0
    while not (is_quiet(runtime) and any(held is fiber for held in runtime.rows())):
        turns += 1
        assert turns < 100, "the barrier poll did not converge; settle() awaited nothing"
        await runtime.settle()

    assert tag(fiber) is FiberState.ACTIVE
    assert "src:install" in log


def test_spawn_transition_leaks_no_count_when_it_cannot_spawn() -> None:
    """§1.10c: the quiescence count is raised only once a transition task exists.

    `spawn` reaches for the running loop, so `divert` called with none — `Fiber.retire()` or a
    `ctx.use` from synchronous code — raises. A count raised before the task would then be a
    count nothing can ever decrement: `settle()` would never return again for that `Runtime`,
    with no error left anywhere to say why, and the count is private so the claim can only be
    measured through the barrier. The raise itself still reaches the caller, which is the
    honest report.

    This is a synchronous test, because the defect needs the absence of a running loop; the
    barrier is then checked in a loop of its own.
    """
    runtime = Runtime()
    spec = Instantiation(
        inject=frozendict(), provide=frozenset(), name="orphan", apply_for=lambda _ctx: _never_applied
    )
    fiber = runtime.instantiate(runtime.root, spec)

    with pytest.raises(RuntimeError, match="no running event loop"):
        runtime.divert(fiber, frozendict())

    async def barrier() -> None:
        async with asyncio.timeout(PATIENCE):
            await runtime.settle()

    asyncio.run(barrier())


def _never_applied() -> None:
    """The `apply` of the orphan fiber above: nothing ever drives it, because nothing loads it."""


async def test_idle_takes_a_failure_once(runtime: Runtime) -> None:
    """§1.10c: `idle()` re-raises the first failure — and **takes** it, so a suite that has
    handled one is not poisoned for every later `idle()`.

    One failure can reach two recorders: `spawn_transition`'s done-callback retrieves every
    transition's exception as that task finishes (which is what keeps a dead transition from
    becoming a never-retrieved exception when nobody is inside `idle()` at the time), and
    `idle()`'s own `gather` returns the exception of a task it was **awaiting at the moment it
    failed** — which is what the gate below arranges and what a test over an already-finished
    task cannot reach. Recorded twice, the second `idle()` re-raises a failure its caller has
    already dealt with, and `quiesce` calls `idle()` in a loop.
    """
    gate = asyncio.Event()

    async def boom() -> None:
        await gate.wait()
        raise RuntimeError("the transition failed")

    runtime.spawn_transition(boom())
    gate.set()

    with pytest.raises(RuntimeError, match="the transition failed"):
        async with asyncio.timeout(PATIENCE):
            await runtime.idle()
    async with asyncio.timeout(PATIENCE):
        await runtime.idle()
    assert is_quiet(runtime)


async def test_settle_is_exact(runtime: Runtime, log: list[str]) -> None:
    """X-1 → core: `settle()` returns only at a quiet state, including when a transition ends
    by starting another.

    The chained `spawn_transition` runs **inside** the finishing task and `add_done_callback`
    fires a turn later, so the count never touches zero between two chained transitions. A
    barrier that returned at the zero-crossing would be seen here: it would return with the
    fiber at LOADING, half way through the unload→reload chain.
    """
    gate = asyncio.Event()
    source_probe = Probe(name="source", log=log)
    row(runtime.root.use(_db_source, source_probe))
    held = row(runtime.root.use(_gated_release, Probe(name="held", log=log, gate=gate)))
    await quiesce(runtime)

    ctx = source_probe.cells["ctx"]
    await source_probe.cells["handle"]()  # the reader enters UNLOADING and blocks in its inverse
    async with asyncio.timeout(PATIENCE):
        while "held:release:begin" not in log:
            await asyncio.sleep(0)
    ctx.set(DB, "db-again")  # the target returns, so the unload will chain into a reload
    async with asyncio.timeout(PATIENCE):
        while goal(held) is NoTarget:
            await asyncio.sleep(0)
    gate.set()

    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert tag(held) is FiberState.ACTIVE
    assert held.inertia is None
    assert is_quiet(runtime)


async def test_shutdown_retires_the_roots_children(runtime: Runtime, log: list[str]) -> None:
    """§1.10c: `shutdown` retires the root's children and settles, and the cascade does the rest.

    Retiring the *direct* children is enough because each one's accumulator holds the `ctx.use`
    inverses of its own children (Definition 52). It is the two writes §2.4's O-Retire closure
    makes, because `FiberLike` carries no `retire`.
    """
    probe = Probe(name="parent", log=log)
    row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    parent = row(runtime.root.use(_parent_of_reader, probe))
    await quiesce(runtime)
    child = row(probe.cells["child"])

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown()

    assert tag(parent) is FiberState.INACTIVE
    assert parent.retired is True
    assert tag(child) is FiberState.INACTIVE
    assert child.retired is True
    assert runtime.store == frozendict()
    assert is_quiet(runtime)


async def test_shutdown_runs_the_roots_own_effects(runtime: Runtime, log: list[str]) -> None:
    """§1.10c: a **root-level** `ctx.effect`'s inverse is run by `shutdown`, after the cascade.

    The marker is ACTIVE precisely so the bootstrap can arm effects on `Runtime.root` (§1.10c:
    "those effects' inverses are what `shutdown` has to run"), and the only cell they land in
    is the marker's own accumulator. Retiring the root's children runs each *child's*
    accumulator through Algorithm 5 Line 26 and never touches the root's, so without this step
    a bootstrap's `root.effect(open_the_log)` is reverted by nothing: a leaked inverse, which
    OD-6 forbids outright. The order is asserted too — the root's own resources are released
    **after** the composition that was built inside them is down.
    """

    def start() -> Inverse:
        log.append("root:effect:start")

        def stop() -> None:
            log.append("root:effect:stop")

        return stop

    runtime.root.effect(start, label="root-level")
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)
    assert "root:effect:start" in log

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown()

    assert log.count("root:effect:stop") == 1
    assert log.index("source:release") < log.index("root:effect:stop")
    assert tag(source) is FiberState.INACTIVE
    assert runtime.store == frozendict()
    assert is_quiet(runtime)


async def test_shutdown_resets_the_markers_accumulator(runtime: Runtime, log: list[str]) -> None:
    """Algorithm 5 Line 27 for the one row that never unloads.

    The marker is not in `rows()`, so no `unload` ever reaches its accumulator: `shutdown` ran
    the chain and left it in place, so the chain the teardown had just consumed survived it —
    and with it the epoch that tells a closed episode from a live one. Two consequences, both
    asserted: every `root.effect` and `root.use` of the process's life stayed reachable off the
    marker for ever (one entry each, holding whatever its closure holds), and a leftover
    background task could still push onto a chain nothing would ever run again, where §1.3's
    per-episode guard is supposed to refuse it.

    Re-running the chain would in fact be inert — every entry is an `arm` handle and those are
    at-most-once — so this is the retention and the epoch, not double application.
    """

    def start() -> Inverse:
        log.append("root:effect:start")
        return lambda: log.append("root:effect:stop")

    runtime.root.effect(start, label="root-level")
    row(runtime.root.use(_inert, Probe(name="child", log=log)))
    await quiesce(runtime)
    marker = runtime.root.fiber
    assert len(marker.dispose.chain) == 2  # the root effect and the `use`
    epoch = marker.dispose.epoch

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown()

    assert log.count("root:effect:stop") == 1
    # `len`, not `== ()`: mypy narrows a tuple by the length assertion above, and a literal
    # empty-tuple comparison then reads as non-overlapping.
    #
    # **The epoch is what pins the reset, and since §11 it is the only half that does.** Each
    # entry here is an `arm` handle, and a handle now discards its own entry from this very
    # chain as its recovery completes, so the chain is empty by the time Line 27 is reached
    # whether or not `shutdown` resets it. The epoch is not: nothing but `reset` bumps it, and
    # it is what §1.3's per-episode guard reads. Verified by reverting `shutdown`'s
    # `self._marker.dispose.reset()` alone — this test still fails, on the line below.
    assert len(marker.dispose.chain) == 0
    assert marker.dispose.epoch == epoch + 1
    # And the closed episode can no longer install onto it (§1.3, OD-7).
    with pytest.raises(DeadContext):
        marker.dispose.push(lambda: None, epoch=epoch)


async def test_shutdown_reverts_the_root_past_the_grace(runtime: Runtime, log: list[str]) -> None:
    """§1.10c: the root's own inverses are reached on the **timeout** exit too.

    The composition that fails to settle inside the grace is the one most likely to be holding
    a root-level resource, so a `shutdown` that ran the marker's accumulator only on the settle's
    happy path would reach it in exactly the case that needs it least. The teardown here is held
    open by a tracked effect's blocking inverse — the disposal task `shutdown` is forbidden to
    cancel — so the grace genuinely expires, the transition is cancelled, and the root's own
    inverse still runs. It is started before `shutdown` is called so that the grace is not also
    the window the disposal has to get going in (`test_shutdown_leaves_a_disposal_task_alone`
    says why).
    """

    def start() -> Inverse:
        log.append("root:effect:start")

        def stop() -> None:
            log.append("root:effect:stop")

        return stop

    gate = asyncio.Event()
    runtime.root.effect(start, label="root-level")
    fiber = row(runtime.root.use(_slow_effect, Probe(name="slow", log=log, gate=gate)))
    await quiesce(runtime)

    fiber.retire()
    async with asyncio.timeout(PATIENCE):
        while "slow:effect:stop:begin" not in log:
            await asyncio.sleep(0)

    async with asyncio.timeout(PATIENCE):
        # The root's unwind is waited for `grace` too, and takes several turns of the loop: a
        # few milliseconds are not enough for them on a loaded machine.
        await runtime.shutdown(grace=0.2)

    assert "slow:effect:stop:end" not in log  # the disposal outlived the grace, uncancelled
    assert log.count("root:effect:stop") == 1  # and the root's own inverse ran regardless

    gate.set()
    async with asyncio.timeout(PATIENCE):
        await runtime.idle()
    assert "slow:effect:stop:end" in log


async def test_shutdown_reports_a_bad_root_inverse(runtime: Runtime, log: list[str]) -> None:
    """§2.9 through `shutdown`: a raising root-level inverse is **recorded**, not propagated.

    `effects.lifo` runs the inverses behind a bad one and raises `RecoveryFailed` at the end, and
    a fiber's equivalent is `fiber.outcome` — nothing propagates out of a transition. The marker
    has no lifecycle and so no outcome, so the failure goes where every other background
    failure goes: `idle()`, the one member that re-raises one. `shutdown` itself stays a method
    a host can call while shutting down.
    """

    def bad() -> Inverse:
        def refuse() -> None:
            raise RuntimeError("the root's own effect refused to release")

        return refuse

    def good() -> Inverse:
        def stop() -> None:
            log.append("root:effect:stop")

        return stop

    runtime.root.effect(bad, label="root-bad")
    runtime.root.effect(good, label="root-good")
    row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    await quiesce(runtime)

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown()

    assert log.count("root:effect:stop") == 1  # the inverse behind the bad one still ran
    with pytest.raises(RecoveryFailed, match="inverses raised while reverting") as reported:
        async with asyncio.timeout(PATIENCE):
            await runtime.idle()

    # The group nests, and that is the shape rather than an accident: the marker's chain holds
    # `ctx.effect`'s dispose handles, and the raise happens one chain down, inside the handle's
    # own `lifo` over that effect's inverses (Algorithm 1 Line 16).
    (nested,) = reported.value.exceptions
    assert isinstance(nested, RecoveryFailed)
    assert [type(exc) for exc in nested.exceptions] == [RuntimeError]


# --- O-Remove and the revision composite ---------------------------------------------------


async def test_root_is_not_a_registry_row(runtime: Runtime, log: list[str]) -> None:
    """The root marker is reachable as `Runtime.root.fiber` and through no enumeration.

    O-Insert's premise is `π ∈ dom(F_γ) ∪ {root}` (paper line 1747), which puts the root
    outside `dom(F_γ)`, and `ctx.registry = dom(F_γ)` (Table 2) is what `rows()` answers. The
    marker is ACTIVE because the root is loaded by definition and because OD-7 would otherwise
    refuse the bootstrap's first `root.use`.
    """
    assert tuple(runtime.rows()) == ()
    marker = runtime.root.fiber
    assert tag(marker) is FiberState.ACTIVE
    assert marker.name == "<root>"

    fiber = row(runtime.root.use(_inert, Probe(name="inert", log=log)))
    await quiesce(runtime)

    assert tuple(runtime.rows()) == (fiber,)
    assert marker not in tuple(runtime.rows())
    assert is_quiet(runtime)


async def test_remove_premises(runtime: Runtime, log: list[str]) -> None:
    """O-Remove enforces all four premises and the uid is never issued again.

    Without `remove` a retired INACTIVE fiber is only *vestigial*: Lemma 62(2) excepts "an
    O-Insert drawing the name `n` or claiming a key of `p_n`", and because `plan_insert`
    quantifies over `dom(F_γ)` unconditionally on lifecycle state, the dead row's provision
    claim would stand for ever — so `Loader.revise`, HMR's entry swap and `patch_isolation`
    would every one of them raise `ProvisionConflict`.
    """
    probe = Probe(name="parent", log=log)
    source = row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    parent = row(runtime.root.use(_parent_of_reader, probe))
    await quiesce(runtime)
    child = row(probe.cells["child"])

    # `τ_n = ⊤`
    with pytest.raises(CordisError, match="not retired"):
        runtime.remove(child)

    # `θ_n = Inactive`, against a state the rules really produce: `retire` writes `τ` and
    # diverts in one synchronous block, so the fiber is retired and UNLOADING right here.
    # Writing `τ` back to arrange this instead is the one thing the design says there is
    # deliberately no API for (Lemma 59(5); §4.4 Configuration on Theorem 80).
    source.retire()
    assert source.retired is True
    assert tag(source) is FiberState.UNLOADING
    with pytest.raises(CordisError, match="θ_n = Inactive"):
        runtime.remove(source)

    # `dom(σ_n) = ∅`. This premise is unreachable in a well-formed state — INACTIVE means the
    # inverses have run, so the fiber provides nothing — so the binding is forged through the
    # public `commit`, which is the write `Context.set`'s own callback makes. Only the forged
    # slot is taken back out: `commit` swaps the **whole** store, so clearing it outright would
    # also withdraw the still-ACTIVE parent's `CACHE` behind its own accumulator's back, and
    # the premises below would then be read against a composition no rule produced.
    await quiesce(runtime)
    assert tag(source) is FiberState.INACTIVE
    held = runtime.store
    runtime.commit(held | {DB.own_realm: Impl(DB, "forged", source, source.ctx)})
    with pytest.raises(CordisError, match="dom.σ_n. = ∅"):
        runtime.remove(source)
    runtime.commit(held)
    assert provided(runtime.store, parent.uid) == frozenset({CACHE})

    # `∀m. π_m ≠ n` — children before their parent
    parent.retire()
    await quiesce(runtime)
    assert tag(child) is FiberState.INACTIVE
    assert child.retired is True
    with pytest.raises(CordisError, match="still the parent of"):
        runtime.remove(parent)

    runtime.remove(child)
    runtime.remove(parent)
    runtime.remove(source)

    # The fifth refusal: a fiber this runtime does not hold. O-Remove's conclusion is the row
    # dropped, so a second call has nothing to drop and says so rather than succeeding twice.
    with pytest.raises(CordisError, match="not a row of this runtime"):
        runtime.remove(source)

    assert tuple(runtime.rows()) == ()
    # The uid is out of use: the allocator is monotone, so no later fiber answers to it.
    fresh = row(runtime.root.use(_inert, Probe(name="fresh", log=log)))
    await quiesce(runtime)
    assert fresh.uid not in {child.uid, parent.uid, source.uid}


async def test_revision_does_not_leak_rows(runtime: Runtime, log: list[str]) -> None:
    """The registry does not grow across repeated revision of one entry.

    §4.4 Configuration's revision composite is `Loader.revise` (U16): retire → deactivate →
    `runtime.remove`, children before parent → reinsert with a fresh `Fiber`. The loader does
    not exist at this unit, so the composite is written out here against `Runtime` alone, which
    is the part O-Remove is responsible for: without the removal the dead row's claim on
    `CACHE` stands and the second revision raises `ProvisionConflict`.
    """
    row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    await quiesce(runtime)
    baseline = len(tuple(runtime.rows()))
    uids: set[int] = set()

    for turn in range(4):
        probe = Probe(name=f"entry{turn}", log=log)
        entry = row(runtime.root.use(_parent_of_reader, probe))
        await quiesce(runtime)
        assert tag(entry) is FiberState.ACTIVE
        child = row(probe.cells["child"])
        uids.add(entry.uid)

        entry.retire()
        await quiesce(runtime)
        runtime.remove(child)  # children before parent, which is what the premise demands
        runtime.remove(entry)
        assert len(tuple(runtime.rows())) == baseline

    assert len(uids) == 4  # a fresh uid per revision, never reused


async def test_remove_releases_the_entry_ctx_use_pushed(runtime: Runtime, log: list[str]) -> None:
    """**§11 (§9.9's open item): O-Remove releases the row, it does not only unregister it.**

    `Context.use` pushes one entry per call onto the **parent's** accumulator, and that entry's
    closures reach the child `Fiber`, its `Context` and its whole configuration. Kept for the
    life of the parent, that is the defect class that motivated the rewrite — a host whose undo
    stack grows per mount/retire — and it was measured here: 501 use → retire → remove cycles
    with a 50 KB configuration left 502 live `Fiber`s, a root chain of 501 entries and ~53 KB
    retained per cycle, growth that tracks the payload rather than a cordis constant.

    O-Remove's premise includes `τ_n = ⊤`, and a retired fiber's O-Retire inverse is the
    identity (`retired` is monotone and `τ` is already ⊥), so the entry may be dropped there
    without changing any semantics. This asserts the release through the public surface alone:
    `FiberLike.dispose.chain` for the parent's chain and a `weakref` per child for the rows
    themselves. The cycle collector is run because a `Fiber` and its `Context` hold each other
    — that cycle is Algorithm 4 Line 8 and is not what this test is about.

    Reverting `Runtime.remove`'s release leaves 300 entries on the root's chain and 300 live
    fibers, which is the measurement above at this test's scale.
    """
    marker = runtime.root.fiber
    alive: list[weakref.ref[Fiber]] = []
    turns = 300

    for turn in range(turns):
        # A configuration big enough that retention would be bytes and not just a count: the
        # payload is reachable from the fiber through `apply`, which `bind_config` folded it
        # into (§1.5), so a retained row retains the whole of it.
        probe = Probe(name=f"holder{turn}", log=log, cells={"payload": "x" * 50_000})
        child = row(runtime.root.use(_inert, probe))
        await quiesce(runtime)
        assert tag(child) is FiberState.ACTIVE
        assert len(marker.dispose.chain) == 1  # one live `use`, one entry

        alive.append(weakref.ref(child))
        child.retire()
        await quiesce(runtime)
        assert tag(child) is FiberState.INACTIVE
        runtime.remove(child)
        del child, probe

    gc.collect()
    assert tuple(runtime.rows()) == ()
    assert marker.dispose.chain == ()  # no entry outlived the row it retires
    assert [ref for ref in alive if ref() is not None] == []
    assert len(alive) == turns  # the cycles really ran


async def test_a_refused_remove_leaves_the_retirement_entry_in_place(
    runtime: Runtime, log: list[str]
) -> None:
    """§11: the release is O-Remove's **conclusion**, so a refused `remove` releases nothing.

    The entry `ctx.use` pushed is the inverse Definition 52 installed — the only thing that
    retires the row. Dropping it ahead of the premises would leave a live row with nothing able
    to take it out of service, which is Lemma 62(2)'s vestige and precisely what §2.4's
    re-check-then-insert split exists to prevent. So the entry is still there after the
    refusal, and still retires the row.
    """
    marker = runtime.root.fiber
    child = row(runtime.root.use(_inert, Probe(name="held", log=log)))
    await quiesce(runtime)
    entry = child.enrolment
    assert entry is not None
    assert marker.dispose.chain == (entry,)

    with pytest.raises(CordisError, match="not retired"):
        runtime.remove(child)

    assert child.enrolment is entry  # the refusal released nothing
    assert marker.dispose.chain == (entry,)

    # And the entry still does its work: disposing it is the route §2.4's closure takes.
    async with asyncio.timeout(PATIENCE):
        await entry()
    await quiesce(runtime)
    assert child.retired is True
    assert tag(child) is FiberState.INACTIVE
    assert len(marker.dispose.chain) == 0  # the handle dropped its own entry (§11, `arm`)

    runtime.remove(child)
    assert child.enrolment is None  # cleared, which is what breaks the fiber ↔ handle cycle
    assert tuple(runtime.rows()) == ()


async def test_reloading_a_parent_in_place_releases_the_children_of_the_old_episode(
    runtime: Runtime, log: list[str]
) -> None:
    """§11's third route, which needs **no** machinery of its own: Line 27's `reset`.

    `Loader._leave` (Algorithm 7 Line 9 under OD-12(a)) follows a `divert(⊥)`, which does not
    retire the parent — `τ` stays ⊥ so the reload's `target_view` can answer non-⊥ — and it drops
    the rows the old episode instantiated between the two halves. Those rows' entries sit on the
    **parent's** accumulator, which Algorithm 5 Line 27 empties wholesale as the episode closes,
    so no discard is reached here at all.

    **It therefore passes with §11's release reverted, and is not its regression test**
    (`test_remove_releases_the_entry_ctx_use_pushed` and the loader's two are): with the chain
    emptied, the only thing still holding a dropped child is the handle it holds in turn, and
    one cycle the collector takes. It is here because §11 had to establish that this third
    route needed no machinery of its own, and a measurement nothing pins is a measurement that
    stops being true.

    The composite is written out against `Runtime` alone (`divert(⊥)` → await → remove the
    children → `refresh`), which is the loader's Line 9 step for step; its own route is
    `test_cordis_loader.py`'s.
    """
    probe = Probe(name="entry", log=log)
    parent = row(runtime.root.use(_parent_of_reader, probe))
    row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    await quiesce(runtime)
    alive: list[weakref.ref[Fiber]] = []
    turns = 60

    for _ in range(turns):
        child = row(probe.cells["child"])
        alive.append(weakref.ref(child))
        runtime.divert(parent, NoTarget)  # L-Leave, with `τ` left ⊥
        await quiesce(runtime)
        assert child.retired is True  # retired by the inverse `ctx.use` installed
        assert len(parent.dispose.chain) == 0  # Line 27 emptied the episode's chain
        runtime.remove(child)
        del child
        runtime.refresh(parent)
        await quiesce(runtime)
        assert tag(parent) is FiberState.ACTIVE
        # The new episode's own three entries and no more: its `ctx.set` handle, its `ctx.use`
        # handle and the inverse the component yielded. A chain that grew by three per turn
        # would be the same defect one level up.
        assert len(parent.dispose.chain) == 3

    gc.collect()
    assert [ref for ref in alive if ref() is not None] == []
    assert len(alive) == turns


# --- Definition 53: provider identity, not value -------------------------------------------


async def test_equal_value_new_provider_reloads(runtime: Runtime, log: list[str]) -> None:
    """Definition 53: a replacement provider installing an **equal** value still reloads its
    dependents, because `fiber.target` tuples provider uids and a uid is never reused.
    """
    first_probe = Probe(name="first", log=log)
    first = row(runtime.root.use(_db_source, first_probe))
    reader = row(runtime.root.use(_db_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)
    assert reader.target == frozendict({DB: first.uid})
    assert log.count("reader:apply:db") == 1

    first.retire()
    await quiesce(runtime)
    assert tag(reader) is FiberState.INACTIVE

    # The dead row is dropped first, which is what O-Remove exists for: `plan_insert`
    # quantifies over `dom(F_γ)` unconditionally on lifecycle state, so a retired INACTIVE
    # provider still claims `DB` and the replacement would be refused before it is inserted.
    runtime.remove(first)
    second = row(runtime.root.use(_db_source, Probe(name="second", log=log)))
    await quiesce(runtime)

    assert second.uid != first.uid
    assert tag(reader) is FiberState.ACTIVE
    assert reader.target == frozendict({DB: second.uid})
    assert log.count("reader:apply:db") == 2  # the same value, a different provider


async def test_a_swapped_provider_leaves_service_before_the_next_episode(
    runtime: Runtime, log: list[str]
) -> None:
    """§11.2: a dependent whose provider is swapped **unloads its old episode before the new
    one begins** — L-Leave then L-Unload then L-Begin, never a second L-Begin on an installed
    fiber.

    Algorithm 5 Lines 6-11 as printed branch on the new target alone, and the port's own
    §2.5a reads Lines 6-8 as L-Begin, "only from `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`" (Table 1's premise). The two
    agree only while no reachable state holds an installed fiber whose target has moved to a
    *different* non-⊥ one, and this is the sequence that holds one:

    1. a `CACHE` provider installs at the realm `first`, a `DB` provider at `second`;
    2. a `DB` dependent isolated to `first` resolves its declaration **through the `CACHE`
       binding** — one binding, two keys (paper line 1082) — and reaches ACTIVE with
       `target = {DB: cache}`;
    3. the host rewrites the dependent's realm table to `second` (Algorithm 7's write) and
       refreshes it: the target moves from `{DB: cache}` to `{DB: source}` with ⊥ never once
       recorded. A withdrawal does not take this route, since Algorithm 3 tells every reader
       of the realm (§12).

    Before `installed` was an input to `decide_refresh`, step 3 answered `"load"`: `apply` ran
    a second time with the first episode's inverses still on `fiber.dispose` (two `ω`s and two
    `apply`s accounted to one episode, which Lemma 59(2) and Theorem 70(3) both forbid), the
    second `committed` overwrote the view the first episode's inverses were going to run
    against, and `dispose.epoch` never moved. The assertions below are that accounting: one
    release per apply, in order, one inverse left on the chain and exactly one Line 27 reset.
    """
    first, second = Realm("first"), Realm("second")
    cache = row(runtime.root.use(_cache_at_realm, Probe(name="cache", log=log, cells={"realm": first})))
    source = row(runtime.root.use(_isolated_source, Probe(name="source", log=log, cells={"realm": second})))
    await quiesce(runtime)

    gate = asyncio.Event()
    reader = row(
        runtime.root.isolate(DB, first).use(_gated_release, Probe(name="reader", log=log, gate=gate))
    )
    await quiesce(runtime)
    assert tag(reader) is FiberState.ACTIVE
    assert goal(reader) == frozendict({DB: cache.uid})  # resolved through the `CACHE` binding
    assert reader.dispose.epoch == 0

    watch = Watch(reader)
    runtime.rewrite_context(reader.ctx, realms=frozendict({DB: second}))
    runtime.refresh(reader)
    # L-Leave, taken synchronously by `refresh`: the dependent is out of service and its inverse
    # is running before any second `apply`.
    async with asyncio.timeout(PATIENCE):
        while "reader:release:begin" not in log and log.count("reader:apply") < 2:
            await asyncio.sleep(0)
    # A second `apply` reached here is the second L-Begin: the loop waits for whichever of the
    # two happens, so the defect fails this assertion rather than the timeout above.
    assert log.count("reader:apply") == 1
    assert tag(reader) is FiberState.UNLOADING
    assert goal(reader) == frozendict({DB: source.uid})  # Line 4's write, which is unconditional

    gate.set()
    await quiesce(runtime)
    await watch.close()

    assert tag(reader) is FiberState.ACTIVE
    assert goal(reader) == frozendict({DB: source.uid})
    assert watch.after(FiberState.ACTIVE)[:4] == [
        FiberState.ACTIVE,
        FiberState.UNLOADING,
        FiberState.LOADING,
        FiberState.ACTIVE,
    ]
    assert [line for line in log if line.startswith("reader:")] == [
        "reader:apply",
        "reader:release:begin",
        "reader:release:end",
        "reader:apply",
    ]
    assert len(reader.dispose.chain) == 1  # the new episode's inverse alone
    assert reader.dispose.epoch == 1  # Line 27 ran exactly once, for the old episode
    assert is_quiet(runtime)


async def test_self_overwrite_is_silent_but_visible(runtime: Runtime, log: list[str]) -> None:
    """Paper lines 3277-3279 with lines 1829-1830: a self-overwrite fires no reload **and** the
    dependent's next read sees the new value.

    Both halves, because a design that cached the value at commit time would pass the first for
    the wrong reason. `fiber.committed` holds the *same* `Impl` object the store holds (R-C), so
    the value is reached through the view, while the target comparison is over provider uids and
    so does not move.
    """
    source_probe = Probe(name="source", log=log)
    source = row(runtime.root.use(_mutating_source, source_probe))
    reader = row(runtime.root.use(_log_reader, Probe(name="reader", log=log)))
    await quiesce(runtime)

    assert log.count("reader:apply:['first']") == 1
    committed = reader.committed
    assert committed is not None
    assert committed[LOG] is runtime.store[LOG.own_realm]

    before = reader.target
    source_probe.cells["entries"].append("second")  # the provider overwrites in place
    runtime.notify(runtime.root, frozenset({LOG}))
    await quiesce(runtime)

    assert reader.target == before  # not observed: the provider's uid did not change
    assert len([line for line in log if line.startswith("reader:apply")]) == 1  # no reload
    assert reader.ctx[LOG] == ["first", "second"]  # but visible, through the shared `Impl`
    assert tag(source) is FiberState.ACTIVE


# --- §6.5: the deliberate `≺` cycle --------------------------------------------------------


async def test_cycle_is_silently_inactive(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory, log: list[str]
) -> None:
    """§6.5: a direct mutual dependency leaves both fibers non-ACTIVE for ever with no error,
    and a third provider frees the satisfiable one.

    Each one's target view is ⊥ until the other is ACTIVE and neither can be ACTIVE first, so
    both sit INACTIVE for the life of the composition — the *required* behaviour, not a defect
    to special-case in `refresh` or `notify`. Theorem 73 and Theorem 80 are not assertable over
    this fixture: Definition 72's acyclicity is a hypothesis of both, so a cycle removes the
    guarantee rather than falsifying it. What is assertable is that the rest of the
    composition reaches `quiet` around the two.
    """
    left = row(runtime.root.use(named(CYCLE, "left_from_right"), toy_config("left")))
    right = row(runtime.root.use(named(CYCLE, "right_from_left"), toy_config("right")))
    rest = row(runtime.root.use(named(CYCLE, "provide_db"), toy_config("rest")))
    await quiesce(runtime)

    assert tag(left) is FiberState.INACTIVE
    assert tag(right) is FiberState.INACTIVE
    assert goal(left) is NoTarget
    assert goal(right) is NoTarget
    assert left.outcome is None
    assert right.outcome is None
    assert ledger.acquired["left"] == 0
    assert ledger.acquired["right"] == 0
    assert tag(rest) is FiberState.ACTIVE
    assert is_quiet(runtime)

    # A third provider of `RIGHT` frees the half that is satisfiable on its own. It is a
    # separate runtime because `right_from_left` already claims `RIGHT` at this realm, and
    # O-Insert's disjointness premise refuses a second claimant before either is inserted.
    freed = Runtime()
    only_left = row(freed.root.use(named(CYCLE, "left_from_right"), toy_config("only-left")))
    row(freed.root.use(_right_source, Probe(name="right-source", log=log)))
    await quiesce(freed)

    assert tag(only_left) is FiberState.ACTIVE
    assert freed.store[LEFT.own_realm].value == "left:right"


# --- the two seams nothing else reaches yet ------------------------------------------------


async def test_rewrite_context_is_the_one_route_to_the_mutator(runtime: Runtime, log: list[str]) -> None:
    """§1.10a and §1.10c: `Runtime.rewrite_context` is the only caller of `Context.rewrite`,
    and the write reaches contexts **already derived** from the one it is made on.

    That is eq. 64: a delimiter or an isolation written on an entry's context is inherited by
    every context derived from it, which is what Algorithm 7 Lines 6 and 8 and §5.2.1's
    `metadata` change all rest on — a derived context would not be the one the entry's children
    already hold, and a copied table would not reach them. The loader goes through this method
    rather than calling the mutator itself, so "loader-only" is a property of the import graph.

    This member has no caller until the loader lands (U16), so it is exercised here against the
    one thing it has to be true of.
    """
    probe = Probe(name="parent", log=log)
    row(runtime.root.use(_db_source, Probe(name="source", log=log)))
    parent = row(runtime.root.use(_parent_of_reader, probe))
    await quiesce(runtime)
    child = row(probe.cells["child"])

    elsewhere = Realm("elsewhere")
    assert parent.ctx.realms(frozenset({DB})) == frozendict({DB: DB.own_realm})
    runtime.rewrite_context(parent.ctx, realms=frozendict({DB: elsewhere}))

    assert parent.ctx.realms(frozenset({DB})) == frozendict({DB: elsewhere})
    assert child.ctx.realms(frozenset({DB})) == frozendict({DB: elsewhere})  # already derived

    runtime.rewrite_context(parent.ctx, tags=frozendict({DB: "delimiter"}))
    assert parent.ctx.tag(DB) == "delimiter"
    assert child.ctx.tag(DB) == "delimiter"

    # A foreign `ContextLike` is refused rather than silently ignored: the mutator is the
    # concrete `Context`'s, and `ContextLike` carries no `rewrite`.
    with pytest.raises(CordisError, match="not a cordis Context"):
        runtime.rewrite_context(FakeContext(runtime, parent), realms=frozendict())


async def test_insert_refuses_a_foreign_fiber(runtime: Runtime) -> None:
    """O-Insert registers only what `instantiate` built, which is the one place the invariant
    "every row this runtime holds came from its own uid allocator" is stated.

    `Context.use` holds the fiber only as a `FiberLike`, so without the check a double could be
    registered and its uid would collide with one the allocator has yet to draw.
    """
    with pytest.raises(CordisError, match="was not built by this runtime"):
        runtime.insert(FakeFiber(uid=99))
    assert tuple(runtime.rows()) == ()


async def test_shutdown_leaves_a_disposal_task_alone(runtime: Runtime, log: list[str]) -> None:
    """§1.10c: `shutdown`'s cancel-after-grace never cancels a **disposal** task.

    `engine.arm` spawns one short-lived `recover` task per effect being disposed, and that task
    is where a tracked effect's inverses actually run, so cancelling it would abandon a teardown
    half-applied — the one thing `shutdown` exists to avoid. The blocking inverse here is the one
    a `ctx.effect` yields, which is what puts it in such a task; the grace expires because the
    gate stays shut until afterwards.

    Two things are worth stating rather than leaving to be discovered. §1.10c's prose says
    `shutdown` "returns with that fiber still UNLOADING"; it does not, because the *transition*
    task is ordinary mid-step work and is cancelled, and both transitions settle their fiber in
    an await-free `finally` — so the fiber reads INACTIVE while its disposal is still in flight.
    And the protection is specific to a tracked effect's own disposal task: an inverse a
    component yields directly runs **inside** the transition task, so cancelling the transition
    cancels that inverse mid-await. Both are reported rather than papered over; the guarantee
    the prose is about — a tracked effect's inverses are not abandoned — is what the last
    assertions check.

    One consequence a §2.5a reviewer asks about: `unload`'s `finally` runs
    `fiber.dispose.reset()` — clearing the chain and bumping the epoch — while `recover` is
    still applying that effect's own inverses out of `arm`'s separate accumulator, so nothing
    is lost (the cells are two) and a push from the closed episode is refused by the epoch
    (§1.3). It is only *safe*, rather than merely unlost, because `shutdown` retired the fiber
    first: `τ` is monotone, so no re-entry can race the inverses still running.
    """
    gate = asyncio.Event()
    fiber = row(runtime.root.use(_slow_effect, Probe(name="slow", log=log, gate=gate)))
    await quiesce(runtime)
    assert "slow:effect:start" in log

    # The teardown is started here rather than by `shutdown`, so the grace period is not also
    # the window the disposal has to get going in: a `shutdown(grace=…)` that fired its timer
    # before `arm` had spawned the `recover` task would cancel the transition with no disposal
    # task to protect, and the assertions below would be about nothing. Retiring first makes
    # the state `shutdown` meets deterministic — a fiber mid-UNLOADING, blocked in a tracked
    # effect's inverse — and `shutdown`'s own retire loop is then Line 3's no-op on it (`τ` is
    # already set, so the recomputed target is ⊥ and equals what is recorded). The other half,
    # that `shutdown` retires the root's children itself, is
    # `test_shutdown_retires_the_roots_children`'s.
    fiber.retire()
    async with asyncio.timeout(PATIENCE):
        while "slow:effect:stop:begin" not in log:
            await asyncio.sleep(0)
    assert tag(fiber) is FiberState.UNLOADING

    async with asyncio.timeout(PATIENCE):
        await runtime.shutdown(grace=0.01)

    assert "slow:effect:stop:begin" in log  # the disposal task started
    assert "slow:effect:stop:end" not in log  # and is still blocked, not cancelled
    assert fiber.retired is True

    gate.set()
    async with asyncio.timeout(PATIENCE):
        await runtime.idle()
    assert "slow:effect:stop:end" in log  # the teardown finished rather than being abandoned
    assert tag(fiber) is FiberState.INACTIVE


# --- a component that uses a providing child -----------------------------------------------


async def test_a_parent_of_a_providing_child_reloads_when_its_dependency_is_replaced(
    runtime: Runtime,
) -> None:
    """The child's row is retired with its creator's episode and dropped at the creator's next
    L-Begin, so the new episode's O-Insert at the child's keys is admitted (Lemma 62(2))."""
    source: Key[str] = Key("source")
    made: Key[str] = Key("made")

    @component(provide=(source,))
    def first(ctx: Any, config: None) -> None:
        ctx.set(source, "one")

    @component(provide=(source,))
    def second(ctx: Any, config: None) -> None:
        ctx.set(source, "two")

    @component(provide=(made,))
    def child(ctx: Any, config: str) -> None:
        ctx.set(made, config)

    @component(inject=(source,))
    def parent(ctx: Any, config: None) -> None:
        ctx.use(child, ctx[source])

    provider = runtime.root.use(first)
    row = runtime.root.use(parent)
    await quiesce(runtime)
    for replacement, expected in ((second, "two"), (first, "one"), (second, "two")):
        assert isinstance(provider, Fiber)
        provider.retire()
        await quiesce(runtime)
        runtime.remove(provider)
        provider = runtime.root.use(replacement)
        await quiesce(runtime)
        assert row.outcome is None
        assert runtime.root.get(made) == expected
    assert [r.name for r in runtime.rows()].count("child") == 1


async def test_a_reload_waits_for_the_old_child_and_takes_its_grandchildren_first(
    runtime: Runtime, log: list[str]
) -> None:
    """A child still reverting when its creator re-begins holds its binding, so the creator
    waits; the grandchild goes first, O-Remove's `∀m. π_m ≠ n`."""
    source: Key[int] = Key("source")
    made: Key[int] = Key("made")
    deeper: Key[int] = Key("deeper")
    gate = asyncio.Event()

    @component(provide=(deeper,))
    def grandchild(ctx: Any, config: None) -> None:
        ctx.set(deeper, 1)

    @component(provide=(made,))
    def child(ctx: Any, config: int) -> Iterator[Inverse]:
        ctx.use(grandchild)

        async def slowly() -> None:
            await gate.wait()
            log.append("child reverted")

        yield slowly
        ctx.set(made, config)

    @component(inject=(source,))
    def parent(ctx: Any, config: None) -> None:
        log.append("parent began")
        ctx.use(child, ctx[source])

    @component(provide=(source,))
    def first(ctx: Any, config: None) -> None:
        ctx.set(source, 1)

    @component(provide=(source,))
    def second(ctx: Any, config: None) -> None:
        ctx.set(source, 2)

    provider = runtime.root.use(first)
    row = runtime.root.use(parent)
    await quiesce(runtime)
    assert isinstance(provider, Fiber)
    provider.retire()
    await provider
    runtime.remove(provider)
    runtime.root.use(second)
    for _ in range(20):
        await asyncio.sleep(0)
    assert log == ["parent began"]  # the second episode is waiting on the first one's child
    gate.set()
    await quiesce(runtime)

    assert log == ["parent began", "child reverted", "parent began"]
    assert row.outcome is None
    assert runtime.root.get(made) == 2
    assert sorted(r.name for r in runtime.rows()) == ["child", "grandchild", "parent", "second"]


async def test_a_reload_waits_for_a_provision_beneath_a_child_that_claims_nothing(
    runtime: Runtime, log: list[str]
) -> None:
    """The child itself declares no provision, so what holds the creator is its grandchild's
    claim: the new episode instantiates that component again, and O-Insert refuses it until the
    old row is gone (Lemma 62(2))."""
    source: Key[int] = Key("source")
    deeper: Key[int] = Key("deeper")
    gate = asyncio.Event()

    @component(provide=(deeper,))
    def grandchild(ctx: Any, config: int) -> None:
        ctx.set(deeper, config)

    @component()
    def child(ctx: Any, config: int) -> Iterator[Inverse]:
        ctx.use(grandchild, config)

        async def slowly() -> None:
            await gate.wait()
            log.append("child reverted")

        yield slowly

    @component(inject=(source,))
    def parent(ctx: Any, config: None) -> None:
        log.append("parent began")
        ctx.use(child, ctx[source])

    @component(provide=(source,))
    def first(ctx: Any, config: None) -> None:
        ctx.set(source, 1)

    @component(provide=(source,))
    def second(ctx: Any, config: None) -> None:
        ctx.set(source, 2)

    provider = runtime.root.use(first)
    top = runtime.root.use(parent)
    await quiesce(runtime)
    assert runtime.root.get(deeper) == 1
    assert isinstance(provider, Fiber)
    provider.retire()
    await provider
    runtime.remove(provider)
    runtime.root.use(second)
    for _ in range(20):
        await asyncio.sleep(0)
    assert log == ["parent began"]  # waiting on the child, for its grandchild's claim
    gate.set()
    await quiesce(runtime)

    assert log == ["parent began", "child reverted", "parent began"]
    assert [fiber.outcome for fiber in runtime.rows()] == [None] * 4
    assert top.outcome is None
    assert runtime.root.get(deeper) == 2


async def test_a_retired_child_that_claims_nothing_and_never_starts_does_not_hold_up_a_reload(
    runtime: Runtime,
) -> None:
    source: Key[int] = Key("source")
    began: list[int] = []

    @component()
    async def stuck(ctx: Any, config: None) -> None:
        await asyncio.Event().wait()

    @component(inject=(source,))
    def parent(ctx: Any, config: None) -> None:
        began.append(ctx[source])
        ctx.use(stuck)

    @component(provide=(source,))
    def first(ctx: Any, config: None) -> None:
        ctx.set(source, 1)

    @component(provide=(source,))
    def second(ctx: Any, config: None) -> None:
        ctx.set(source, 2)

    provider = runtime.root.use(first)
    runtime.root.use(parent)
    async with asyncio.timeout(PATIENCE):
        while not began:
            await asyncio.sleep(0)
        assert isinstance(provider, Fiber)
        provider.retire()
        await provider
        runtime.remove(provider)
        runtime.root.use(second)
        while began != [1, 2]:
            await asyncio.sleep(0)


async def test_awaiting_a_use_waits_for_the_component_to_begin(runtime: Runtime) -> None:
    """`use` arms the O-Insert as a task; the await gives it its turn."""
    made: Key[int] = Key("made")

    @component(provide=(made,))
    async def slow(ctx: Any, config: None) -> None:
        await asyncio.sleep(0)
        ctx.set(made, 1)

    async with asyncio.timeout(PATIENCE):
        fiber = runtime.root.use(slow)
        assert isinstance(fiber, Fiber)
        await fiber

    assert fiber.state is FiberState.ACTIVE
    assert runtime.root.get(made) == 1


async def test_a_composition_comes_up_on_a_loop_whose_task_factory_runs_tasks_eagerly() -> None:
    """A host may set `asyncio.eager_task_factory` on its loop (Textual does). A transition that
    ran inside `create_task` would finish before `divert` wrote LOADING over its result, leaving
    the fiber LOADING for ever with nothing in flight."""
    base, derived = Key[str]("base"), Key[str]("derived")

    @component(provide=(base,))
    def first(ctx: Any, config: object) -> None:
        ctx.set(base, "a")

    @component(inject=(base,), provide=(derived,))
    def second(ctx: Any, config: object) -> None:
        ctx.set(derived, ctx[base] + "b")

    loop = asyncio.get_running_loop()
    before = loop.get_task_factory()
    loop.set_task_factory(asyncio.eager_task_factory)
    try:
        runtime = Runtime()
        dependent, provider = runtime.root.use(second), runtime.root.use(first)
        async with asyncio.timeout(PATIENCE):
            await runtime.settle()
            await runtime.idle()
        assert (provider.state, dependent.state) == (FiberState.ACTIVE, FiberState.ACTIVE)
        assert runtime.root.get(derived) == "ab"
        await runtime.shutdown()
        assert runtime.root.get(derived) is None
    finally:
        loop.set_task_factory(before)


# --- what a derived context reaches (Definitions 24/25, Algorithm 6) -------------------------


async def test_access_does_not_climb_into_another_realm(runtime: Runtime) -> None:
    """Algorithm 6 climbs the fiber chain, and an ancestor's view was resolved at the ancestor's
    realms. A context that resolves `k` at another realm (Definition 24) reaches none of it, by
    `ctx[k]` or by `ctx.get(k)`, though it declares no key at all."""
    secret = Key[str]("secret")
    reached: list[tuple[str, str | None, bool]] = []

    def reading(name: str) -> Component[None]:
        @component(name=name)
        def made(ctx: Any, config: None) -> None:
            try:
                ctx[secret]
            except UndeclaredAccess:
                reached.append((name, ctx.get(secret), secret in ctx))
            else:
                reached.append((name, ctx[secret], True))
            if name == "child":
                ctx.use(reading("grandchild"))

        return made

    @component(provide=(secret,))
    def provider(ctx: Any, config: None) -> None:
        ctx.set(secret, "outer")

    @component(inject=(secret,))
    def holder(ctx: Any, config: None) -> None:
        ctx.use(reading("beside"))
        ctx.isolate(secret).use(reading("child"))

    runtime.root.use(provider)
    runtime.root.use(holder)
    await quiesce(runtime)

    assert sorted(reached) == [("beside", "outer", True), ("child", None, False), ("grandchild", None, False)]
    await runtime.shutdown()


async def test_a_sealed_context_reaches_nothing_but_what_it_exposes(runtime: Runtime) -> None:
    """`seal` is `isolate` of every key but the exposed ones, keys nothing has named yet among
    them: what is used on it reads none of the outer bindings, by `ctx[k]` or `ctx.get(k)`, and
    what it provides is its own. Rows under one seal share its realms and so link; another seal
    draws others."""
    secret, shown, later, own = Key[str]("secret"), Key[str]("shown"), Key[str]("later"), Key[str]("own")
    seen: dict[str, Any] = {}

    @component(provide=(secret, shown))
    def provider(ctx: Any, config: None) -> None:
        ctx.set(secret, "outer secret")
        ctx.set(shown, "outer shown")

    @component()
    def undeclaring(ctx: Any, config: None) -> None:
        for key in (secret, shown):
            seen[f"get {key.name}"] = ctx.get(key)
            seen[f"has {key.name}"] = key in ctx
        seen["shown"] = ctx[shown]
        seen["ctx"] = ctx

    @component(provide=(own,))
    def giving(ctx: Any, config: None) -> None:
        ctx.set(own, "inner")

    @component(inject=(own,))
    def taking(ctx: Any, config: None) -> None:
        seen.setdefault("linked", []).append(ctx[own])

    @component(inject=(secret, shown))
    def holder(ctx: Any, config: None) -> None:
        inside = ctx.seal((shown,))
        seen["inside"] = inside
        for made in (undeclaring, giving, taking):
            inside.use(made)
        ctx.seal((shown,)).use(giving)  # beside the first seal's, not against it

    runtime.root.use(provider)
    runtime.root.use(holder)
    await quiesce(runtime)

    assert (seen["get secret"], seen["has secret"]) == (None, False)
    assert (seen["get shown"], seen["has shown"], seen["shown"]) == ("outer shown", True, "outer shown")
    with pytest.raises(UndeclaredAccess):
        seen["ctx"][secret]
    assert seen["linked"] == ["inner"] and seen["inside"].get(own) == "inner"
    assert runtime.root.get(own) is None  # nothing leaks out either

    @component(provide=(later,))
    def late(ctx: Any, config: None) -> None:
        ctx.set(later, "bound after the seal")

    runtime.root.use(late)
    await quiesce(runtime)
    assert runtime.root.get(later) == "bound after the seal"
    assert seen["ctx"].get(later) is None and seen["inside"].get(later) is None

    inner = seen["inside"].seal(())  # a seal within a seal exposes only what it names
    assert inner.get(own) is None and inner.get(shown) is None
    assert seen["inside"].seal((own,)).get(own) == "inner"
    await runtime.shutdown()
