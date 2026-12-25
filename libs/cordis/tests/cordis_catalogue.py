"""The toy components the test partitions are drawn from (DESIGN.md §4).

Every component below is configured through `ToyConfig`, which carries its own `name` and a
`ledger` it reports every acquire/release to — the only channel a catalogue component has back
to a test's `Ledger` fixture, since `@component`-decorated functions take only `(ctx, config)`
and the ledger is not one of the toy keys. `ledger` is typed against a small local `Protocol`
(`_LedgerLike`) rather than imported from `conftest`, so this test-support module does not
import the one that (lazily) imports it back.

**Every component releases through the inverse it yields, never through a `finally` around a
bare `yield`.** That shape is not a style choice and the difference is the whole point of the
ledger. `engine.execute` drives a component's async generator to exhaustion during *loading*
(§2.1: "yield every step normally, then raise `StopAsyncIteration` on the next call"), folding
each yielded value into the fiber's accumulator, and nothing in the port ever calls `aclose()`
on it — the undo is `await fiber.dispose()` over the yielded inverses alone (§2.5 Line 26). A
`try: yield / finally: release` component therefore runs its `finally` at the *end of its own
load*, one `__anext__` later, so its ledger comes back balanced whether or not the fiber was
ever unloaded, and §4.2's "a leaked inverse is observable" asserts nothing at all. Yielding the
inverse is also what makes the release cancellation-safe: `execute` records each inverse into
the sink before any later await (§2.1), where a generator abandoned mid-iteration runs its
`finally` at an arbitrary later time, or never.

A component yields **only its own** inverse. `ctx.set` (§2.2) and `ctx.use` (§2.4) are
`ctx.effect` calls that register their own inverses on the same accumulator, so a component
that also unset a key or retired its child would unwind it twice.

Every key used below is one of `conftest.TOY_KEYS`, which is where the whole toy vocabulary is
defined: `Key` equality is by `name` while `own_realm` is drawn per *object* (§1.2), so a
near-duplicate minted here would compare equal to the key of the same name there and still
resolve to a second store slot. The four keys beyond the original five (`IDS`, `COUNTER`,
`LEFT`, `RIGHT`) exist for the three components §4.2's catalogue description names that a plain
`Key(name)` cannot express — a provider whose key is witnessed-commutative, a key whose `≃_k`
forgets a monotone counter, and a deliberate `≺` cycle — and each carries, at its definition in
`conftest.py`, the declaration (`commutative=True`, a custom `eq`) that makes the component
below mean anything.

Every component but the three exported partitions and `ToyConfig` is module-private:
`cordis_catalogue` is not a `test_*`/`conftest` module, so an unreferenced public name here
would be a real `over-exposed-module-symbol` finding, not one that clears when a later unit
lands.
"""

from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from libs.cordis.tests.conftest import BUS, CACHE, COUNTER, DB, IDS, LEFT, LOG, PORT, RIGHT

from cordis import Component, Effect, Inverse, Key, Update, component

__all__ = ["CONFLUENT", "CYCLE", "FAILING", "PARTIAL", "ToyConfig"]


def _toy[C](
    apply: Callable[[Any, C], Effect],
    /,
    *,
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
    update: Update[C] | None = None,
) -> Component[C]:
    """`component`, called with the effect function first.

    `component` is the two-call decorator §1.6 fixes, and mypy solves a generic function's type
    variables at the *outer* call: `component(provide=(DB,))(_provide_db)` fixes `C` before it
    ever sees `_provide_db`, so `C` lands ambiguous and the config type of every constant below
    would be `Any` (verified against this repository's mypy). Taking the effect function as an
    argument puts `C` in one call's parameters, where it is solved from the function's own
    `config` annotation — which is what keeps a catalogue component's `ToyConfig` checked.
    """
    return component(inject=inject, provide=provide, name=name, update=update)(apply)


class _LedgerLike(Protocol):
    """What a catalogue component needs of `conftest.Ledger`, named locally so this module
    does not import the one that imports it back."""

    def acquire(self, name: str, /) -> None: ...
    def release(self, name: str, /) -> None: ...
    def live(self, name: str, /) -> int: ...


@dataclass(frozen=True, slots=True)
class ToyConfig:
    """Every catalogue component's `config`: its own ledger name, the ledger to report to,
    and one extra `flag` the conditionally-provisioning component below reads."""

    name: str
    ledger: _LedgerLike
    flag: bool = True


def _releasing(config: ToyConfig, /) -> Inverse:
    """The inverse a catalogue component yields: release exactly what it acquired, once."""

    def release() -> None:
        config.ledger.release(config.name)

    return release


# --- CONFLUENT: total, never-failing -------------------------------------------------------


async def _provide_db(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A pure provider: installs `DB` and nothing else."""
    config.ledger.acquire(config.name)
    ctx.set(DB, "db")
    yield _releasing(config)


async def _consume_db(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A pure consumer: declares `DB`, installs nothing."""
    config.ledger.acquire(config.name)
    _ = ctx[DB]
    yield _releasing(config)


async def _cache_from_db(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A chain: depends on `DB`, provides `CACHE`."""
    config.ledger.acquire(config.name)
    value = ctx[DB]
    ctx.set(CACHE, f"cache:{value}")
    yield _releasing(config)


async def _bus_from_db(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """One arm of the diamond: depends on `DB`, provides `BUS`."""
    config.ledger.acquire(config.name)
    value = ctx[DB]
    ctx.set(BUS, f"bus:{value}")
    yield _releasing(config)


async def _port_from_db(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """The other arm of the diamond: depends on `DB`, provides `PORT`."""
    config.ledger.acquire(config.name)
    value = ctx[DB]
    ctx.set(PORT, len(value))
    yield _releasing(config)


async def _diamond_sink(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """The diamond's bottom: depends on both `BUS` and `PORT`, installs nothing."""
    config.ledger.acquire(config.name)
    _ = ctx[BUS]
    _ = ctx[PORT]
    yield _releasing(config)


async def _child_noop(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A trivial child, instantiated by the self-instantiating parent below."""
    config.ledger.acquire(config.name)
    yield _releasing(config)


_CHILD_COMPONENT = _toy(_child_noop, name="child_noop")


async def _self_instantiating_parent(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A parent that instantiates one child of its own (Algorithm 4): retiring the parent
    is specified to cascade into the child (`test_instantiation_cascades`).

    It yields its own release and nothing else: `ctx.use`'s own inverse is the child's
    O-Retire (Definition 52), already on this fiber's accumulator.
    """
    config.ledger.acquire(config.name)
    ctx.use(_CHILD_COMPONENT, ToyConfig(name=f"{config.name}/child", ledger=config.ledger))
    yield _releasing(config)


async def _provide_ids(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A provider whose key is **witnessed-commutative** (§4.2): a fresh-id table.

    `IDS` is declared `commutative=True`, which is Definition 46's witness — two allocations
    in either order reach the same table — and the port cannot check it (paper line 1461), so
    the only way a suite exercises the hypothesis Theorem 43 supplies is against a key that
    claims it. The value is drawn from the ledger's own live count, so a second instantiation
    under one ledger installs a *different* id and the claim is not vacuous.
    """
    config.ledger.acquire(config.name)
    ctx.set(IDS, config.ledger.live(config.name))
    yield _releasing(config)


async def _provide_counter(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A provider at a key whose `≃_k` **forgets a monotone counter** (§4.2).

    `COUNTER`'s `eq` is `lambda a, b: True`, which is paper lines 2416-2419 exactly: "each
    binding is restored only up to what its key's equivalence forgets, so a monotone allocator
    is not rewound". The installed value differs between two runs of one history (it is the
    ledger's live count), so a `store_equiv` comparison under `==` separates them and one
    under `≃_K` does not — which is the difference every §4.3 property is stated across, and
    which no other key in the vocabulary can witness.
    """
    config.ledger.acquire(config.name)
    ctx.set(COUNTER, config.ledger.live(config.name))
    yield _releasing(config)


_PROVIDE_DB = _toy(_provide_db, provide=(DB,), name="provide_db")
_CONSUME_DB = _toy(_consume_db, inject=(DB,), name="consume_db")
_CACHE_FROM_DB = _toy(_cache_from_db, inject=(DB,), provide=(CACHE,), name="cache_from_db")
_BUS_FROM_DB = _toy(_bus_from_db, inject=(DB,), provide=(BUS,), name="bus_from_db")
_PORT_FROM_DB = _toy(_port_from_db, inject=(DB,), provide=(PORT,), name="port_from_db")
_DIAMOND_SINK = _toy(_diamond_sink, inject=(BUS, PORT), name="diamond_sink")
_SELF_INSTANTIATING_PARENT = _toy(_self_instantiating_parent, name="self_instantiating_parent")
_PROVIDE_IDS = _toy(_provide_ids, provide=(IDS,), name="provide_ids")
_PROVIDE_COUNTER = _toy(_provide_counter, provide=(COUNTER,), name="provide_counter")

CONFLUENT: tuple[Component[Any], ...] = (
    _PROVIDE_DB,
    _CONSUME_DB,
    _CACHE_FROM_DB,
    _BUS_FROM_DB,
    _PORT_FROM_DB,
    _DIAMOND_SINK,
    _SELF_INSTANTIATING_PARENT,
    _PROVIDE_IDS,
    _PROVIDE_COUNTER,
)
"""Total, never-failing components (Theorem 80, Lemma 79, `test_quiescent_equals_static_load`).

No two of them provide one key, so the whole partition can be instantiated together at one
realm without meeting O-Insert's `∀m. p ∩ p_m = ∅` premise (§2.4)."""


# --- PARTIAL: CONFLUENT plus a conditionally-provisioning component ------------------------


async def _maybe_provide_log(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A conditionally-provisioning component (paper line 3396 permits this): installs
    `LOG` only when `config.flag` is set, so it is legally non-total on its own provision.

    It provides `LOG` rather than a key `CONFLUENT` already provides, for two reasons: a second
    claim on one key raises `ProvisionConflict` before the fiber is even inserted (§2.4), and a
    key something else installs unconditionally could not witness the gap anyway.
    """
    config.ledger.acquire(config.name)
    if config.flag:
        ctx.set(LOG, ["conditional-log"])
    yield _releasing(config)


async def _consume_log(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """`_maybe_provide_log`'s dependent, which is what makes Lemma 77's negative case visible.

    Definition 74 reads `p`, the keys a component *may* provide, not `dom(σ)`: with
    `flag=False` this fiber is still **supported** (`LOG ∈ p` of a supported provider) and
    never becomes ACTIVE, so the support set strictly exceeds the ACTIVE set — the gap
    Definition 76's totality closes and `test_partial_provision_breaks_it` asserts. With no
    declarer of `LOG` in the partition there is nothing for the missing install to withhold,
    and the fixture would prove nothing either way.
    """
    config.ledger.acquire(config.name)
    _ = ctx[LOG]
    yield _releasing(config)


_MAYBE_PROVIDE_LOG = _toy(_maybe_provide_log, provide=(LOG,), name="maybe_provide_log")
_CONSUME_LOG = _toy(_consume_log, inject=(LOG,), name="consume_log")

PARTIAL: tuple[Component[Any], ...] = (*CONFLUENT, _MAYBE_PROVIDE_LOG, _CONSUME_LOG)
"""`CONFLUENT` plus a conditionally-provisioning component **and its dependent** (Lemma 77's
negative case, X-4). The dependent is not decoration: see `_consume_log`."""


# --- FAILING: CONFLUENT plus a raising iteration and a bad inverse -------------------------


async def _raises_on_second_iteration(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """An iteration failure (§4.4): its first step installs and succeeds, its second raises,
    so the fiber settles INACTIVE carrying the error (R-G) rather than retrying.

    The first step yields a **real** release inverse, so the partial accumulator `execute`
    keeps across the raise (§2.1) is observable: a failed load still withdraws everything its
    completed iterations installed, which is Corollary 69 holding along the Failure route.
    """
    config.ledger.acquire(config.name)
    yield _releasing(config)
    raise RuntimeError(f"{config.name} failed on its second iteration")


async def _bad_inverse(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """A bad inverse (§2.9): the yielded inverse always raises instead of releasing, so a
    leaked acquire is observable (`conftest.Ledger`) and `lifo` must run the inverses behind
    it regardless.

    **This component's acquire is never released, by construction**, so `Ledger.balanced()` is
    false for any history that loads it: a suite over `FAILING` asserts the balance per
    component name, or over the non-failed fibers, never globally.
    """
    config.ledger.acquire(config.name)

    def refuse_to_release() -> None:
        raise RuntimeError(f"{config.name}'s inverse refused to release")

    yield refuse_to_release


_RAISES_ON_SECOND_ITERATION = _toy(_raises_on_second_iteration, name="raises_on_second_iteration")
_BAD_INVERSE = _toy(_bad_inverse, name="bad_inverse")

FAILING: tuple[Component[Any], ...] = (*CONFLUENT, _RAISES_ON_SECOND_ITERATION, _BAD_INVERSE)
"""`CONFLUENT` plus a raising iteration and a bad inverse (the §4.4 Failure suite, §2.9, and a
confluence comparison restricted to the non-failed fibers). `_bad_inverse` leaks its acquire on
purpose, so no assertion over this partition may be a global `Ledger.balanced()`."""


# --- CYCLE: CONFLUENT plus a deliberate `≺` cycle ------------------------------------------


async def _left_from_right(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """One half of the deliberate `≺` cycle (§6.5): declares `RIGHT`, provides `LEFT`."""
    config.ledger.acquire(config.name)
    ctx.set(LEFT, f"left:{ctx[RIGHT]}")
    yield _releasing(config)


async def _right_from_left(ctx: Any, config: ToyConfig) -> AsyncIterator[Inverse]:
    """The other half: declares `LEFT`, provides `RIGHT`.

    Neither of the two ever activates. Each one's target view is `Unsatisfied` until the other
    is ACTIVE, and neither can become ACTIVE first, so both sit INACTIVE for the life of the
    composition with no error raised anywhere — which §6.5 states is the *required* behaviour,
    not a defect to special-case in `refresh` or `notify`. Its effect function below is
    therefore dead code at runtime; it is written out so the component is a real `ℑΓ` that
    `drive` and the `_drive` harness can exercise in isolation, where the environment can be
    satisfied by hand and the body does run.
    """
    config.ledger.acquire(config.name)
    ctx.set(RIGHT, f"right:{ctx[LEFT]}")
    yield _releasing(config)


_LEFT_FROM_RIGHT = _toy(_left_from_right, inject=(RIGHT,), provide=(LEFT,), name="left_from_right")
_RIGHT_FROM_LEFT = _toy(_right_from_left, inject=(LEFT,), provide=(RIGHT,), name="right_from_left")

CYCLE: tuple[Component[Any], ...] = (*CONFLUENT, _LEFT_FROM_RIGHT, _RIGHT_FROM_LEFT)
"""`CONFLUENT` plus a deliberate `≺` cycle (§6.5, X-3, `calculus.acyclic`).

**Theorem 73 and Theorem 80 are not assertable over this partition.** Definition 72's
acyclicity is a *hypothesis* of both, so a cycle removes the guarantee rather than falsifying
it; what this fixture is for is the two behaviours §6.5 does fix — the involved fibers stay
INACTIVE for ever with no error, and the rest of the composition reaches `quiet` around them —
plus the load-time report over the declarations alone that §6.5 says a runtime *can* make and
X-3 would build. The two components also never release, because they never load: an assertion
over this partition is per component name, never a global `Ledger.balanced()`."""
