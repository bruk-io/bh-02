"""The read-only view: `fibers`, `bindings`, `explain`'s rendering of what a failed fiber would
be running against (R-H), `FiberInfo.label` as the one place `FAILED` exists with its origin
beside it (R-G), and `Inspection.quiet` agreeing with `calculus.quiet`.

Every test but the two pure `FiberInfo.label` ones drives the **real** `Runtime` from the
bootstrap (`runtime.root.use(...)`, which §2.4 licenses) and reads it only through `Inspection`'s
public surface. `conftest`'s fakes are unused here: what is under test is a read-only view of
Algorithm 5 actually happening, not a recording of calls to it.

`quiesce`/`settled` below are the barrier `test_cordis_lifecycle.py` already names for this
purpose, duplicated locally because `conftest.py` is not this unit's to add a shared helper to:
quiescence is the fiber-level transition (§1.10c), so `idle()` *and* `settle()`, looped and
bounded by `asyncio.timeout` so a hang is a failure rather than a stuck suite.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from libs.cordis.tests.conftest import DB, Ledger, ToyConfigFactory
from libs.cordis.tests.cordis_catalogue import CONFLUENT, CYCLE, FAILING, ToyConfig

from cordis import (
    Component,
    Effect,
    Fiber,
    FiberInfo,
    FiberLike,
    FiberState,
    Inspection,
    Inverse,
    Key,
    NoTarget,
    Origin,
    RecoveryFailed,
    Runtime,
    Update,
    calculus,
    component,
)

PATIENCE = 5.0
"""The outer bound on every wait in this file, matching `test_cordis_lifecycle.py`'s own."""


# --- the harness -----------------------------------------------------------------------------


@pytest.fixture
def runtime() -> Runtime:
    """A fresh `Runtime`, built outside the event loop like any other value."""
    return Runtime()


def named(components: tuple[Component[Any], ...], name: str, /) -> Component[Any]:
    """One catalogue component out of a partition: its members are module-private there."""
    for candidate in components:
        if candidate.name == name:
            return candidate
    raise AssertionError(f"no component named {name!r} in this partition")


def row(fiber: FiberLike, /) -> Fiber:
    """The concrete `Fiber` a `ctx.use` returned.

    `Context.use` answers a `FiberLike`, which carries Definition 49's fields but not
    `Fiber.retire`; every fiber a `Runtime` builds is a `Fiber` (`Runtime.insert` refuses any
    other), and this is where that is stated once instead of at each call
    (`test_cordis_lifecycle.py`'s own helper, for the same reason).
    """
    assert isinstance(fiber, Fiber)
    return fiber


def tag(fiber: FiberLike, /) -> FiberState:
    """A fiber's current `state`, read through a call so an earlier narrowing `assert` does not
    keep mypy comparing a later read against the same literal across the awaits between them
    (`test_cordis_lifecycle.py`'s own `tag` helper, for the same reason)."""
    return fiber.state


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


def calculus_state(runtime: Runtime, /) -> calculus.State:
    """A `calculus.State` built from the same live data `Inspection` reads, for the
    "`quiet()` agrees with `calculus.quiet`" acceptance.

    One `Row` per live fiber, with its own slice of the live store as its `table` — so
    `calculus.sigma` reconstructs exactly the union `Inspection`'s own `Runtime` carries — and
    every lifecycle-step field `calculus.quiet` never reads (`apply`, `parent`, `remaining`,
    `accumulator`) set to a value that states nothing rather than something untrue: `quiet`
    reads only `state`, `outcome`, `retired`, `inject`, `table` and `committed` (via
    `decisions.quiet`'s projection), so this is the whole slice the claim needs.

    **It assumes no test in this file isolates a key.** The calculus reads every key at §4.1's
    one shared realm (the empty `ρ`, at which `realm_of` is `key.own_realm`), which is the
    realm a live `Context` that isolates nothing resolves to as well — so the live store's
    keys and the oracle's agree. A test that called `ctx.isolate` would move the live binding
    to another realm, `calculus._target` would recompute every target as ⊥, and the agreement
    assertions below would silently stop comparing anything. None of them does.
    """
    fibers = {
        fiber.uid: calculus.Row(
            inject=fiber.inject,
            provide=fiber.provide,
            apply=None,
            parent=calculus.Root,
            table=frozendict(
                {realm: impl for realm, impl in runtime.store.items() if impl.fiber.uid == fiber.uid}
            ),
            retired=fiber.retired,
            state=fiber.state,
            remaining=(),
            accumulator=(),
            committed=fiber.committed,
            outcome=fiber.outcome,
        )
        for fiber in runtime.rows()
    }
    return calculus.State(fibers=frozendict(fibers), next_uid=max(fibers, default=0) + 1)


def local[C](
    apply: Callable[[Any, C], Effect],
    /,
    *,
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str,
    update: Update[C] | None = None,
) -> Component[C]:
    """`component`, called with the effect function first — the same shape
    `cordis_catalogue._toy` uses and for the same reason: `component(...)` fixes the decorator's
    type variable at the outer call, before it ever sees the decorated function, so a component
    built any other way would type as `Component[Never]`. Passing `update=update` through (even
    though no test here declares one) is what carries `C` into that first call at all: `update`
    is the only parameter of `component`'s signature whose static type mentions `C`."""
    return component(inject=inject, provide=provide, name=name, update=update)(apply)


async def _failing_dependent(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A component this file owns, not `cordis_catalogue`'s: it **declares `DB`**, unlike
    either of the catalogue's two failing components, so its recomputed target (R-H) names a
    real provider instead of the trivially-empty target an injectless component always has."""
    config.ledger.acquire(config.name)
    _ = ctx[DB]
    yield lambda: config.ledger.release(config.name)
    raise RuntimeError(f"{config.name} failed on its second iteration")


FAILING_DEPENDENT = local(_failing_dependent, inject=(DB,), name="failing_dependent")


_BLOCKED: Key[str] = Key("blocked_value")
"""A key of this file's own, so the blocking component below can `ctx.set` something and make
the LOADING-vs-ACTIVE gap in `Runtime.store` observable, without claiming a key any catalogue
component provides."""


@dataclass(frozen=True, slots=True)
class _GatedConfig:
    """The config of the one component in this file that blocks mid-iteration: a name and
    ledger like `ToyConfig`'s, plus the `asyncio.Event` its load waits on."""

    name: str
    ledger: Ledger
    gate: asyncio.Event


async def _blocking(ctx: Any, config: _GatedConfig) -> AsyncIterator[Inverse]:
    """Installs `_BLOCKED` and then blocks, so the fiber sits at `LOADING` — not quiet by eq.
    49's third clause — with a binding already in `Runtime.store` that `σ_γ` must not yet
    count (the fiber providing it is not ACTIVE)."""
    config.ledger.acquire(config.name)
    ctx.set(_BLOCKED, "partial")
    await config.gate.wait()
    yield lambda: config.ledger.release(config.name)


BLOCKING = local(_blocking, provide=(_BLOCKED,), name="blocking")


async def _arming(ctx: Any, config: _GatedConfig) -> AsyncIterator[Inverse]:
    """The canonical plugin shape §1.10c's ruling is about: the fiber's own load finishes while
    an armed `ctx.effect` iterator it started keeps running, blocked between two of its yields.

    `settle()` counts `spawn_transition`'s tasks and nothing else, so it returns with this
    iterator still mid-iteration — and `Inspection.quiet()` has to agree with it, because eq.
    49 reads fiber rows alone and can see no effect task.
    """

    async def background() -> AsyncIterator[Inverse]:
        config.ledger.acquire(f"{config.name}:step1")
        yield lambda: config.ledger.release(f"{config.name}:step1")
        await config.gate.wait()
        config.ledger.acquire(f"{config.name}:step2")
        yield lambda: config.ledger.release(f"{config.name}:step2")

    ctx.effect(background, label=f"{config.name}:background")
    config.ledger.acquire(config.name)
    yield lambda: config.ledger.release(config.name)


ARMING = local(_arming, name="arming")


async def _withdrawing(ctx: Any, config: _GatedConfig) -> AsyncIterator[Inverse]:
    """Installs `_BLOCKED` and yields an inverse that blocks, so a test can read the view while
    the fiber sits at `UNLOADING` with its binding **still in `Runtime.store`**.

    Algorithm 5 Line 26 runs the accumulator LIFO, and the `ctx.set` above was pushed first, so
    its withdrawal runs *behind* this inverse: eq. 46 must stop counting the binding when the
    fiber leaves ACTIVE, one step before anything is actually withdrawn (paper line 1688).
    """
    config.ledger.acquire(config.name)
    ctx.set(_BLOCKED, "held")

    async def release() -> None:
        await config.gate.wait()
        config.ledger.release(config.name)

    yield release


WITHDRAWING = local(_withdrawing, provide=(_BLOCKED,), name="withdrawing")


# --- FiberInfo.label (pure) --------------------------------------------------------------------


def test_label_is_the_state_name_when_healthy() -> None:
    """Table 2's four tags, unchanged, for a fiber carrying no outcome."""
    info = FiberInfo(
        uid=1,
        name="provide_db",
        state=FiberState.ACTIVE,
        origin="none",
        outcome=None,
        target=frozendict(),
        committed=frozendict(),
        retired=False,
        parent=None,
    )
    assert info.label == "ACTIVE"


@pytest.mark.parametrize("origin", ["iteration", "recovery"])
def test_label_shows_failed_with_its_origin(origin: Origin) -> None:
    """**The one place `FAILED` exists** (R-G), with the origin alongside: an operator reading
    a stuck composition needs to tell a non-re-enterable `"iteration"` failure from a
    re-enterable `"recovery"` one at a glance."""
    info = FiberInfo(
        uid=1,
        name="reader",
        state=FiberState.INACTIVE,
        origin=origin,
        outcome=RuntimeError("boom"),
        target=NoTarget,
        committed=NoTarget,
        retired=False,
        parent=None,
    )
    assert info.label == f"FAILED ({origin})"


# --- fibers() / bindings() over a live, quiescent Runtime --------------------------------------


async def test_fibers_projects_the_settled_registry_excluding_the_root(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    provider = named(CONFLUENT, "provide_db")
    consumer = named(CONFLUENT, "consume_db")
    runtime.root.use(provider, toy_config("provider"))
    runtime.root.use(consumer, toy_config("consumer"))
    await quiesce(runtime)

    infos = Inspection(runtime).fibers()

    assert [info.uid for info in infos] == sorted(info.uid for info in infos)
    by_name = {info.name: info for info in infos}
    assert set(by_name) == {"provide_db", "consume_db"}
    # `fibers()` is `dom(F_γ)` (Table 2: "enumerated through ctx.registry"), which the root
    # marker is not a member of — `Runtime.rows()` excludes it and `π` projects to None here.
    assert runtime.root.fiber.uid not in {info.uid for info in infos}
    assert all(info.parent is None for info in infos)
    for info in by_name.values():
        assert info.state is FiberState.ACTIVE
        assert info.label == "ACTIVE"
        assert info.outcome is None
        assert info.origin == "none"
        assert info.retired is False


async def test_fibers_projects_the_uid_digest_of_target_and_committed(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """R-C's **uid-only** projection, on both of the two view fields.

    `FiberInfo.committed` is `digest(fiber.committed)`, the same reading `calculus._recorded`
    gives `Row.committed`, so the one comparison eq. 49's ACTIVE line makes — `target == ω` —
    is a comparison of two maps of the same shape and `quiet()` is not quietly comparing a
    `Key → Impl` view against a `Key → Uid` target. It also pins **R-D** on the other side: an
    injectless component's target is the real, satisfied `frozendict()` and never ⊥.
    """
    runtime.root.use(named(CONFLUENT, "provide_db"), toy_config("provider"))
    runtime.root.use(named(CONFLUENT, "consume_db"), toy_config("consumer"))
    await quiesce(runtime)

    infos = {info.name: info for info in Inspection(runtime).fibers()}
    provider, consumer = infos["provide_db"], infos["consume_db"]

    assert consumer.target == frozendict({DB: provider.uid})
    assert consumer.committed == consumer.target  # settled at its target: eq. 49's ACTIVE line
    assert provider.target is not NoTarget  # R-D: declaring nothing is satisfied...
    assert provider.target == frozendict()  # ...so the target is the real empty map, not ⊥
    assert provider.committed == frozendict()


async def test_bindings_equals_the_store_at_quiescence(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """`bindings()` is `σ_γ` (the ACTIVE-only union), not `runtime.store` as such — the two
    only *coincide* once every provider has settled, which is this test; the gap between them
    while a provider is still LOADING is `test_quiet_is_false_mid_transition_and_calculus_agrees`.
    """
    provider = named(CONFLUENT, "provide_db")
    runtime.root.use(provider, toy_config("provider"))
    await quiesce(runtime)

    bindings = Inspection(runtime).bindings()

    assert bindings == runtime.store  # true here because provide_db is ACTIVE, not in general
    (impl,) = bindings.values()
    assert impl.value == "db"
    assert impl.key.name == "db"


def test_a_bare_runtime_reads_as_empty_and_quiet(runtime: Runtime) -> None:
    """The bootstrap's own state, before anything is used: no rows, no bindings, and quiet.

    `quiet(γ)` is a `∀` over `dom(F_γ)`, so the empty registry satisfies it vacuously — and
    `explain()` says `"(no fibers)"` rather than the empty string a `join` over nothing gives,
    because a view that renders nothing cannot be told from one that failed to read.
    """
    view = Inspection(runtime)

    assert view.fibers() == ()
    assert view.bindings() == {}
    assert view.quiet() is True
    assert calculus.quiet(calculus_state(runtime)) is True
    assert view.explain() == "(no fibers)"


# --- quiet() over a quiescent, a stuck and a failed composition, each cross-checked ------------


async def test_quiet_agrees_with_calculus_quiet_for_a_quiescent_and_a_stuck_composition(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """A diamond (every fiber reaches ACTIVE) beside a deliberate `≺` cycle (§6.5: neither of
    its two fibers ever activates, with no error anywhere) — both parts quiet, and the whole
    composition's quietness is what `Inspection.quiet()` and `calculus.quiet()` must agree on,
    reading the same live projection through two independent routes to the one `decisions.quiet`.
    """
    for toy_name in ("provide_db", "cache_from_db", "bus_from_db", "port_from_db", "diamond_sink"):
        runtime.root.use(named(CONFLUENT, toy_name), toy_config(toy_name))
    left = named(CYCLE, "left_from_right")
    right = named(CYCLE, "right_from_left")
    runtime.root.use(left, toy_config("left"))
    runtime.root.use(right, toy_config("right"))
    await quiesce(runtime)

    infos = {info.name: info for info in Inspection(runtime).fibers()}
    assert infos["diamond_sink"].state is FiberState.ACTIVE
    assert infos["left_from_right"].state is FiberState.INACTIVE  # stuck, not failed
    assert infos["right_from_left"].state is FiberState.INACTIVE
    assert infos["left_from_right"].outcome is None  # §6.5: no error anywhere

    assert Inspection(runtime).quiet() is True
    assert calculus.quiet(calculus_state(runtime)) is True


async def test_quiet_admits_a_failed_fiber_and_calculus_agrees(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """§4.4: "`quiet` admits a failed fiber whatever its target view" — asserted on both the
    live view and the oracle it is a projection of, over the same data.
    """
    failing = named(FAILING, "raises_on_second_iteration")
    sibling = named(CONFLUENT, "provide_db")
    runtime.root.use(failing, toy_config("boom"))
    runtime.root.use(sibling, toy_config("sibling"))
    await quiesce(runtime)

    infos = {info.name: info for info in Inspection(runtime).fibers()}
    failed = infos["raises_on_second_iteration"]
    assert failed.state is FiberState.INACTIVE
    assert failed.outcome is not None
    assert failed.origin == "iteration"
    assert failed.label == "FAILED (iteration)"
    assert infos["provide_db"].state is FiberState.ACTIVE  # the sibling keeps running

    assert Inspection(runtime).quiet() is True
    assert calculus.quiet(calculus_state(runtime)) is True


async def test_quiet_is_false_mid_transition_and_calculus_agrees(runtime: Runtime, ledger: Ledger) -> None:
    """The agreement claim is vacuous if both routes only ever answer `True`: eq. 49's third
    clause makes a fiber mid-LOADING or mid-UNLOADING **not quiet whatever it carries**, which
    is also the one place the two routes could genuinely diverge — `calculus._target`
    *recomputes* a target through `target_view`, while `Inspection` reads the recorded live
    `fiber.target` field, and the two are only guaranteed to agree at quiescence. This also
    exercises `bindings()`'s ACTIVE filter: the blocked fiber's own `ctx.set` is already in
    `Runtime.store` while it is still LOADING, and `σ_γ` must not count it yet.
    """
    gate = asyncio.Event()
    fiber = runtime.root.use(BLOCKING, _GatedConfig(name="blocked", ledger=ledger, gate=gate))

    def _set_is_visible() -> bool:
        return _BLOCKED in {impl.key for impl in runtime.store.values()}

    # `ctx.set` arms its own install through a separately spawned task (§2.2), so reaching the
    # `await gate.wait()` suspension takes more than one event-loop turn past the `use` that
    # started loading this fiber: wait for the actual condition rather than guessing a turn count.
    async with asyncio.timeout(PATIENCE):
        while not (tag(fiber) is FiberState.LOADING and _set_is_visible()):
            await asyncio.sleep(0)

    assert Inspection(runtime).quiet() is False
    assert calculus.quiet(calculus_state(runtime)) is False
    assert _BLOCKED in {impl.key for impl in runtime.store.values()}  # installed already...
    assert not Inspection(runtime).bindings()  # ...but its fiber is not ACTIVE, so σ_γ excludes it

    gate.set()
    await quiesce(runtime)

    assert tag(fiber) is FiberState.ACTIVE
    assert Inspection(runtime).quiet() is True
    assert calculus.quiet(calculus_state(runtime)) is True
    (impl,) = Inspection(runtime).bindings().values()
    assert impl.key is _BLOCKED


async def test_quiet_and_bindings_exclude_a_fiber_mid_unload(runtime: Runtime, ledger: Ledger) -> None:
    """The other half of both filters: eq. 49's third clause on **UNLOADING**, and eq. 46
    dropping a leaving fiber's table before its withdrawal has run.

    "Taking the union over ACTIVE fibers alone is what lets a fiber cease to provide before it
    has withdrawn anything" (paper line 1688) — so while this fiber's own inverse blocks, its
    binding is still in `Runtime.store` and must already be out of `σ_γ`, and the state is not
    quiet however the row's target and view compare.
    """
    gate = asyncio.Event()
    fiber = row(runtime.root.use(WITHDRAWING, _GatedConfig(name="leaver", ledger=ledger, gate=gate)))
    await quiesce(runtime)
    assert tag(fiber) is FiberState.ACTIVE
    assert len(Inspection(runtime).bindings()) == 1

    fiber.retire()
    async with asyncio.timeout(PATIENCE):
        while tag(fiber) is not FiberState.UNLOADING:
            await asyncio.sleep(0)

    assert _BLOCKED in {impl.key for impl in runtime.store.values()}  # not withdrawn yet...
    assert not Inspection(runtime).bindings()  # ...and already out of σ_γ
    assert Inspection(runtime).quiet() is False
    assert calculus.quiet(calculus_state(runtime)) is False
    assert Inspection(runtime).fibers()[0].label == "UNLOADING"  # no outcome: this is no failure

    gate.set()
    await quiesce(runtime)

    assert tag(fiber) is FiberState.INACTIVE
    assert not runtime.store  # the withdrawal behind the blocked inverse ran after all
    assert ledger.balanced()
    assert Inspection(runtime).quiet() is True
    assert calculus.quiet(calculus_state(runtime)) is True


async def test_a_retired_fiber_with_a_bad_inverse_reads_failed_recovery(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """The `"recovery"` origin and `retired` through the **live** projection, not a hand-built row.

    §1.7's `Origin`: a `RecoveryFailed` from an *inverse* is not §4.4's "effect function that
    raised", so the fiber keeps both the error and where it came from, and `inspection` reports
    them separately — which is the whole reason `label` renders the origin, a `"recovery"`
    failure being re-enterable where an `"iteration"` one is not. `cordis_catalogue`'s
    `bad_inverse` leaks its acquire by construction (§2.9), so the ledger is read per name here
    and never globally.
    """
    fiber = row(runtime.root.use(named(FAILING, "bad_inverse"), toy_config("refuser")))
    await quiesce(runtime)
    assert tag(fiber) is FiberState.ACTIVE
    assert Inspection(runtime).fibers()[0].label == "ACTIVE"  # healthy until its inverse runs

    fiber.retire()  # τ_n := ⊤, so the target becomes ⊥ and unload runs the bad inverse
    await quiesce(runtime)

    (info,) = Inspection(runtime).fibers()
    assert info.state is FiberState.INACTIVE  # R-G: FAILED is no lifecycle state
    assert info.retired is True
    assert info.origin == "recovery"
    assert info.label == "FAILED (recovery)"
    assert isinstance(info.outcome, RecoveryFailed)  # §2.9's wrapper, not the inverse's own error
    assert ledger.live("refuser") == 1  # the leaked acquire §2.9 promises
    assert info.committed is NoTarget  # Line 28 discarded the view
    assert info.target is NoTarget  # retired: Definition 53's first case

    # §4.4's amendment holds for a recovery failure too: `has_outcome` is any outcome.
    assert Inspection(runtime).quiet() is True
    assert calculus.quiet(calculus_state(runtime)) is True
    assert "FAILED (recovery)" in Inspection(runtime).explain()


async def test_quiet_holds_while_an_armed_effect_iterator_still_runs(
    runtime: Runtime, ledger: Ledger
) -> None:
    """§1.10c: the unit of quiescence is the fiber-level transition and **nothing else**.

    `settle()` counts `spawn_transition`'s tasks only, so it returns with an armed `ctx.effect`
    iterator blocked mid-iteration — and `Inspection.quiet()` must agree with it, since eq. 49
    reads fiber rows alone and can see no effect task. The agreement is what the design calls
    "by construction", and this is the only place it is read through `Inspection`: nothing but
    `settle()` is awaited here, because `quiesce()`'s `idle()` would wait for the very iterator
    whose still running is the point.
    """
    gate = asyncio.Event()
    fiber = runtime.root.use(ARMING, _GatedConfig(name="armer", ledger=ledger, gate=gate))
    async with asyncio.timeout(PATIENCE):
        while tag(fiber) is not FiberState.ACTIVE:
            await asyncio.sleep(0)
    async with asyncio.timeout(PATIENCE):
        await runtime.settle()

    assert settled(runtime)
    assert ledger.live("armer:step1") == 1  # the armed iterator took its first step...
    assert ledger.acquired["armer:step2"] == 0  # ...and is still blocked between two yields
    assert Inspection(runtime).quiet() is True
    assert calculus.quiet(calculus_state(runtime)) is True

    gate.set()
    async with asyncio.timeout(PATIENCE):
        await runtime.idle()

    assert ledger.live("armer:step2") == 1  # it ran on past the barrier that already returned
    assert Inspection(runtime).quiet() is True


# --- explain() distinguishes the three -----------------------------------------------------


async def test_explain_distinguishes_quiescent_stuck_and_failed(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    provider = named(CONFLUENT, "provide_db")
    consumer = named(CONFLUENT, "consume_db")
    left = named(CYCLE, "left_from_right")
    right = named(CYCLE, "right_from_left")
    runtime.root.use(provider, toy_config("provider"))
    runtime.root.use(consumer, toy_config("consumer"))
    runtime.root.use(left, toy_config("left"))
    runtime.root.use(right, toy_config("right"))
    runtime.root.use(FAILING_DEPENDENT, toy_config("boom"))
    await quiesce(runtime)

    view = Inspection(runtime)
    rendered = view.explain()
    lines = rendered.splitlines()

    # Two lines per projected row, and every row rendered: `explain()` is a view of the whole
    # registry, so a row it dropped — one whose `parent` named no projected fiber, say — would
    # be the one failure an operator reading it could not notice.
    assert len(lines) == 2 * len(view.fibers())

    def detail(name: str, /) -> str:
        """The `running against:` line below the one header naming `name`."""
        header = next(line for line in lines if name in line)
        return lines[lines.index(header) + 1].strip()

    # quiescent: an ACTIVE fiber, labelled plainly and not also matching some other line's tag
    provider_line = next(line for line in lines if "provide_db" in line)
    assert "ACTIVE" in provider_line
    assert "INACTIVE" not in provider_line
    assert "FAILED" not in provider_line
    assert detail("provide_db") == "running against: {}"  # R-D: declaring nothing is satisfied
    # stuck: INACTIVE with no FAILED label, no outcome, and a ⊥ target for either cycle fiber
    left_line = next(line for line in lines if "left_from_right" in line)
    assert "INACTIVE" in left_line
    assert "FAILED" not in left_line
    assert ":" not in left_line  # §6.5: no outcome rendered, because there is none to render
    assert "right_from_left" in rendered
    assert detail("left_from_right") == "running against: ⊥"  # unresolved, so it ought not run
    assert detail("right_from_left") == "running against: ⊥"
    # failed: FAILED with its origin, and R-H's point — the recomputed target is shown, not ⊥
    failed_line = next(line for line in lines if "failing_dependent" in line)
    assert "FAILED (iteration)" in failed_line
    assert "failed on its second iteration" in failed_line  # the outcome itself, for an operator
    assert detail("failing_dependent") == "running against: {db}"  # not ⊥ merely for failing


async def test_fibers_and_explain_nest_a_self_instantiating_parent(
    runtime: Runtime, ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """§1.15's paper construct for `explain()` is "a rendered tree", not a flat list: a
    self-instantiating component's child (Algorithm 4, `test_instantiation_cascades`) renders
    nested beneath it, which is what `FiberInfo.parent` is for.
    """
    parent_component = named(CONFLUENT, "self_instantiating_parent")
    runtime.root.use(parent_component, toy_config("parent"))
    await quiesce(runtime)

    infos = {info.name: info for info in Inspection(runtime).fibers()}
    parent = infos["self_instantiating_parent"]
    child = infos["child_noop"]
    assert parent.parent is None  # instantiated directly on the root
    assert child.parent == parent.uid

    lines = Inspection(runtime).explain().splitlines()
    assert len(lines) == 2 * len(infos)  # every row, twice: a header and its target

    def column(index: int, /) -> int:
        """How far line `index` is indented."""
        return len(lines[index]) - len(lines[index].lstrip())

    parent_index = next(i for i, line in enumerate(lines) if "self_instantiating_parent" in line)
    child_index = next(i for i, line in enumerate(lines) if "child_noop" in line)
    assert child_index == parent_index + 2  # straight after its parent's own two lines
    assert column(child_index) > column(parent_index)  # nested, not merely later
    # **And nested past its parent's detail line**, which is the assertion that distinguishes a
    # tree from two interleaved columns: an indent step narrower than the detail line's own
    # would put a child's header to the *left* of what its parent is running against.
    assert column(child_index) > column(parent_index + 1)
    assert column(child_index + 1) > column(child_index)  # the child's own detail, deeper still
