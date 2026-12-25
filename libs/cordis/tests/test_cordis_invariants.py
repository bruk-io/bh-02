"""Random histories: Theorems 64/68/70/71/73/80, Corollary 69, Lemmas 77/78/79, the
hypothesis-negating cases, and shell-vs-`calculus` conformance - the conformance comparison
restricted to *iteration* failures, since the calculus models no recovery failure.

DESIGN.md §4.2's seven steps, as this file realizes them:

1. a catalogue over `conftest.TOY_KEYS`, in two halves. The §4.3 results stated over **whole
   histories** are read against a history captured from the live runtime (step 6), which needs
   every stage boundary, so they run over the recording components of this file - the
   catalogue's own shapes (pure provider, pure consumer, chain, diamond, self-instantiating
   parent, the `IDS` provider whose key declares Definition 46's witness, the `COUNTER` provider
   whose `≃_k` forgets a monotone counter, a raising iteration) with a journal added. The
   results stated at an **endpoint** - Lemma 77, Theorem 80, §4.3.5 - read nothing but the final
   store and the lifecycle tags, so they run over the real partitions (`confluent`, `partial`,
   `failing`). **Which fixture a property runs against is part of the property**: `CONFLUENT`
   for Theorem 80 and the static-load comparison, `PARTIAL` for Lemma 77's negative case,
   `FAILING` for confluence restricted to the non-failed fibers. `CYCLE` appears nowhere here:
   Definition 72's acyclicity is a *hypothesis* of both Theorem 73 and Theorem 80, so a cycle
   removes the guarantee rather than falsifying it, and §6.5's own behaviour is
   `..._lifecycle.py::test_cycle_is_silently_inactive`;
2. `conftest.Ledger` counts acquire/release per component, so a leaked inverse is observable.
   **No assertion over `FAILING` may be a global `Ledger.balanced()`**: `_bad_inverse` leaks its
   acquire by construction, so the balance is read per component name there;
3. a seeded random sequence of **orchestration inputs only** - a `use` per component and a
   `retire` of a seeded subset, which are the inputs Theorem 80 fixes - with the lifecycle steps
   interleaved by the event loop, the interleaving varied by the number of `asyncio.sleep(0)`
   turns between inputs. One retirement is issued **while the load is still in flight**
   (`MID_LOAD_TURNS`), which is the only input shape that turns a target mid-load and so the
   only route to an L-Divert; without it a captured history holds eight of the nine rules;
4. every check that reads the store or the ledger is preceded by `await runtime.idle()` **as
   well as** `settle()`. `settle()` is exact for the *fiber-level transition*, and an armed
   `ctx.effect` iterator is deliberately not counted (§1.10c), so **`settle()` alone does not
   guarantee store stability** and a check that assumed it would be asserting over a state that
   is still moving. `_quiesce` is the one barrier every test here goes through;
5. the same input sequence under a different interleaving, compared with `store_equiv` and, up
   to a `calculus.rename` bijection, with `state_equiv` (Theorem 80);
6. the same run captured as a `trace.Trace` and replayed through `calculus.apply_step` as the
   oracle: Theorem 68's counterfactual is the other fibers' `calculus.state_map`s composed
   (`_counterfactual`; `trace.replay(skip={n})` checks premises a state map does not have),
   Corollary 69's is the same composition at a closed episode, Lemma 78 is `trace.transpose` and
   Lemma 79 is `trace.delete_episode`. **This asyncio-versus-calculus pass is an extrapolation, not an
   instance of the theorems**: the theorems quantify over sequences of *rules*, and the shell's
   trace is one such sequence only insofar as `test_shell_conforms_to_the_calculus` establishes
   that it is;
7. a step budget from `trace.bound` - `(K+3)(V(n)+1)` per fiber - so non-termination fails
   rather than hangs, except in `test_assumption_is_load_bearing`, which asserts a budget *is*
   exceeded.

**Theorems 70 and 71 are read here as properties of every episode** a seeded run produced -
`test_ordering_brackets_every_episode` and `test_resolution_coherence_over_histories`. §4.1
states both against the live runtime, in `..._ordering.py`, where one scenario is built to
exhibit the overlap; what this file adds is the same two claims over histories nobody designed,
which is what §4's own file table assigns it.

**Lemma 59 is read per fiber, not per cell kind** (`_lemma59`). `trace.writes` reports a
`Cell(uid, kind)`, and the subset check §4.1 prescribes drops the uid - which accepts three
writes the lemma forbids. The helper's docstring says which clauses the subset carries and which
three it has to state itself, and `test_the_per_step_check_discriminates` holds it to them.

**Scheduling-order assertions are forbidden** (paper lines 1913-1917: the rules are
nondeterministic and the relation commits to no order among them). Nothing below asserts the
order two fibers' steps come out in; what is asserted is the quiescent result, each step's
admissibility, and each step's write inventory.

**What the projector cannot see, and what it does about it** (`_capture`). X-2 is not built, so
`Runtime` exposes no observation hook, and the only honest capture is what a component can
report of itself: the fiber it is running as, each stage it performs, the end of its program,
its raise, and its inverses running. Three lifecycle steps leave no trace in that report, and
each is a tag write the shell makes synchronously inside `refresh` (Algorithm 5 Lines 4-11):

- **L-Leave** and **L-Divert** are inserted as *repairs*: where an observed step has no premise
  satisfied, the projector first takes an applicable L-Leave or **aborting** L-Divert, which is
  the only way a fiber reaches the UNLOADING state its inverses witness. Both write one control
  field and no binding, so no repair can manufacture store content - and that is a *checked*
  fact rather than a claim about Table 1: a **landing** L-Divert's `Ψ^t` is `pr₁ ∘ i`, which
  performs `remaining[0]` and so can install a provision the component never reported, so the
  repair takes only the alternative whose `Ψ^t` is `idΓ` and
  `test_shell_conforms_to_the_calculus` asserts that no repair wrote a table. A repair may fall
  at a fiber other than the blocked step's, because a dependent's L-Leave is itself blocked
  until its provider has left `σ_γ`; what bounds it is that a repair takes only a step the
  rules say *applies*, and `repaired` records why that makes it the forced step;
- **L-Unload** is observed through the inverses every recording component yields; what a
  diverted fiber that installed nothing leaves unobserved is closed by the **completion** pass,
  which may take a step only at a fiber the live runtime shows as INACTIVE - so the projector
  never invents a transition the shell did not make.

A run for which no admissible completion exists fails `test_shell_conforms_to_the_calculus`,
which is what that test is for. That test also compares the captured endpoint against the live
store and the live tags, so a projection that quietly dropped a stage fails rather than passing
vacuously.
"""

import asyncio
import dataclasses
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from libs.cordis.tests.conftest import BUS, CACHE, COUNTER, DB, IDS, LEFT, LOG, PORT, Ledger

from cordis import (
    Component,
    Effect,
    Fiber,
    FiberLike,
    FiberState,
    Impl,
    Inspection,
    Inverse,
    Key,
    KeyEq,
    Runtime,
    Store,
    Uid,
    calculus,
    component,
    trace,
)
from cordis.calculus import EqLookup, Root, Row, Spec, Stage, State, Step
from cordis.decisions import digest
from cordis.trace import Episode, Trace, Violation

PATIENCE = 10.0
"""The outer bound on every wait here; nothing below sleeps for a duration."""

SEEDS = (7, 11, 13)
"""The input orders every captured-history property is read over.

Three rather than one because a property stated over histories is tested by histories and one
run is one sample; three rather than thirty because each is a real asyncio run and this suite is
run on every change to the shell."""

MID_LOAD_TURNS = 2
"""How many event-loop turns after a `use` a fiber of `two_stage` is suspended mid-load.

The one place a number of turns is load-bearing, and it is measured rather than guessed: a `use`
returns before its own O-Insert (Algorithm 1 Line 18), the insert and the refresh land on the
next turn, and the third is where `two_stage`'s own `await` sits - so a retirement issued here
turns the target of a fiber that is **LOADING**, and Algorithm 5 Line 15's guard then fails at
an iteration boundary. That is the only route to an **L-Divert** in a captured history: a
retirement after `_quiesce` meets a settled fiber and takes L-Leave, and one issued a turn
earlier meets a fiber whose `apply` has not started and takes nothing observable at all.
`test_per_step_invariants` asserts the rule is reached, so a shell change that moves this window
fails there rather than silently costing the suite a rule."""

PATCH_ISOLATION_IS_EXEMPT = "Loader.patch_isolation"
"""The one path **exempt** from the per-step Lemma 59 conformance check (§2.7(2)).

It rewrites `d_n`/`p_n` on a live fiber, which is precisely what Lemma 59(5) forbids, so a
per-step check over it is *specified* to fail; `..._loader.py::test_patch_isolation_equals_
revision` - the fast path and `revise` reaching `≃_K`-equal stores from one state - is what
stands in its place. It is named here rather than left as a silent gap, so that removing the
exemption is a visible change: `test_shell_conforms_to_the_calculus` asserts that nothing it
drives reaches this path, and whoever makes `patch_isolation` conformant deletes this constant.
"""


# --- the two equivalences every comparison is read at --------------------------------------


def _key_eq(key: Key[Any, Any], /) -> KeyEq[Any]:
    """The key's own `≃_k`, and `==` for a key declaring none.

    Written here rather than taken from `calculus`, which ships no default deliberately (§1.8):
    a suite that **contrasts** the two readings needs both as first-class arguments, and a
    shared default would be reached for where the contrast is the subject.
    """
    return key.eq if key.eq is not None else (lambda left, right: bool(left == right))


def _strict_eq(key: Key[Any, Any], /) -> KeyEq[Any]:
    """`==` at every key - the reading paper lines 2416-2419 reject outright, kept as an
    argument so a test can assert that the weaker reading is the one the paper claims."""
    return lambda left, right: bool(left == right)


EQ: EqLookup = _key_eq
"""`≃_K`'s per-key equivalence: what every §4.3 property below is stated up to."""

STRICT: EqLookup = _strict_eq
"""The `==` reading, for the one place the contrast is the subject."""


# --- the live harness -----------------------------------------------------------------------


@pytest.fixture
def runtime() -> Runtime:
    """A fresh `Runtime`; `__init__` touches no event loop, so this is an ordinary fixture."""
    return Runtime()


def _row(fiber: FiberLike, /) -> Fiber:
    """The concrete `Fiber` a `ctx.use` returned, for the members `FiberLike` does not carry."""
    assert isinstance(fiber, Fiber)
    return fiber


def _settled(runtime: Runtime, /) -> bool:
    """Whether every row is at a settled tag with no transition handle left."""
    return all(
        fiber.inertia is None and fiber.state in (FiberState.INACTIVE, FiberState.ACTIVE)
        for fiber in runtime.rows()
    )


async def _quiesce(runtime: Runtime, /, *, turns: int = 60) -> None:
    """§4.2 step 4's barrier: `idle()` **and** `settle()` until nothing is in flight.

    Both, and in that order, because `settle()` counts the fiber-level transition alone: an
    armed `ctx.effect` iterator is not one, so `settle()` can return over a store that is still
    moving - which §1.10c states as the consequence the test plan has to honour. `idle()` also
    re-raises the first failure of an owned task, so a dead transition reaches the test instead
    of becoming a never-retrieved exception.
    """
    async with asyncio.timeout(PATIENCE):
        for _ in range(turns):
            await runtime.idle()
            await runtime.settle()
            if _settled(runtime):
                return
    raise AssertionError("the composition never reached a settled state")


def _parent_of(fiber: FiberLike, runtime: Runtime, /) -> Uid | Root:
    """`π_n` as the calculus reads it: the parent's uid, or `Root` for a root-level fiber.

    The root marker is not a registry row (§1.10c), so a fiber instantiated on `Runtime.root`
    has `π = root`. Decided by comparing against **the marker's own uid** rather than by "not a
    row": the marker is an ordinary `Fiber` drawn from the same allocator and simply never
    inserted, so the two readings agree today - but "not a row" would also absorb a parent that
    *was* a row and was removed, reporting a `π` of `root` for a fiber whose parent is gone,
    which `well_formed` clause (1) and O-Remove's `∀m. π_m ≠ n` would then both read as sound.
    Read through `ContextLike.fiber`, the public route to it, since `under-exposed-access` binds
    this suite as well.
    """
    holder = fiber.parent.fiber.uid
    if holder == runtime.root.fiber.uid:
        return Root
    assert any(row.uid == holder for row in runtime.rows()), (
        f"fiber {fiber.uid}'s parent (fiber {holder}) is neither a registry row nor the root "
        f"marker, so no `π` the calculus reads describes it"
    )
    return holder


def _projected(runtime: Runtime, /) -> State:
    """A `calculus.State` over the live registry: one `Row` per fiber, with its own slice of the
    live store as its `table`.

    `apply` is `None` - a token the calculus reads as the unit iteration, writing nothing
    (§1.8b) - because none of the predicates these live tests read consults it: `support` reads
    `(τ, π, d, p)`, `active_set` reads `θ`, and `store_equiv` reads the tables alone. A
    projection that invented a program would state something untrue of a fiber whose stages this
    view never saw; `_capture` is where a program is reconstructed, and it reconstructs it from
    what the component reported performing.

    It assumes **no key is isolated**: the calculus reads every key at §4.1's one shared realm,
    which is the realm a live `Context` that isolates nothing resolves to as well. Nothing in
    this file isolates.
    """
    registry = tuple(runtime.rows())
    fibers = {
        fiber.uid: Row(
            inject=fiber.inject,
            provide=fiber.provide,
            apply=None,
            parent=_parent_of(fiber, runtime),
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
        for fiber in registry
    }
    return State(fibers=frozendict(fibers), next_uid=max(fibers, default=0) + 1)


def _values(state: State, /) -> dict[str, Any]:
    """The store as a key-name-to-value map, so a failure report reads as a store."""
    return {impl.key.name: impl.value for row in state.fibers.values() for impl in row.table.values()}


# --- the recording catalogue ----------------------------------------------------------------
# `CONFLUENT`'s shapes with a journal added, because a captured history needs every stage
# boundary and a `cordis_catalogue` component reports nothing. Each one appends to the shared
# `Journal` as it runs, so the journal is a serialization of the run as it happened - one
# source, rather than two sampled timelines a projector would have to merge.


@dataclass(slots=True)
class Journal:
    """What a run reported about itself, in the order it happened."""

    events: list[tuple[Any, ...]] = field(default_factory=list)

    def add(self, *event: Any) -> None:
        """Append one event."""
        self.events.append(event)


@dataclass(frozen=True, slots=True)
class Script:
    """A recording component's config: its ledger name, the ledger, and the journal."""

    name: str
    ledger: Ledger
    journal: Journal


def _written[C](
    apply: Callable[[Any, C], Effect],
    /,
    *,
    inject: Iterable[Key[Any, Any]] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
) -> Component[C]:
    """`component`, called with the effect function first.

    `cordis_catalogue._toy` says why: mypy solves a generic decorator's type variables at the
    outer call, so `component(provide=…)(fn)` would leave `C` ambiguous and every config below
    typed `Any`. Taking the effect function as an argument puts `C` in one call's parameters,
    and the annotation on `decorate` is what carries it into the outer call.
    """
    decorate: Callable[[Callable[[Any, C], Effect]], Component[C]] = component(
        inject=inject, provide=provide, name=name
    )
    return decorate(apply)


def _releasing(config: Script, /) -> Inverse:
    """The inverse a recording component yields: release once, and say so.

    Yielded, never run from a `finally` around a bare `yield`: `engine.execute` drives the
    generator to exhaustion during *loading*, so a `finally` would run at the end of the load
    and the ledger would balance whether or not the fiber ever unloaded (`cordis_catalogue`'s
    own docstring). The journal entry is what makes the L-Unload observable at all.
    """

    def release() -> None:
        config.ledger.release(config.name)
        config.journal.add("inverse", config.name)

    return release


def _entered(ctx: Any, config: Script, /) -> None:
    """What every recording component does first: acquire, report the fiber it is running as -
    which is how the journal's names carry the uids the runtime drew - and arm the effect whose
    inverse reads the live store once the rest of the accumulator has run.

    Armed before anything else, it is the oldest entry on the accumulator and so the last to
    revert (Definition 18): what it reads is `g_n^u(γ^u)` as the runtime left it, and a
    recovery that skips, reorders or truncates the accumulator either reads something else or
    never reaches it.
    """
    config.ledger.acquire(config.name)
    config.journal.add("enter", config.name, ctx.fiber.uid)
    host = ctx.host

    def arming() -> Inverse:
        def unwound() -> None:
            config.journal.add("unwound", config.name, host.store)

        return unwound

    ctx.effect(arming)
    _resolution(ctx, config)


def _resolution(ctx: Any, config: Script, /) -> None:
    """Report whether this iteration runs against the resolution its episode committed to
    (Theorem 71's eq. 58), read off the **live** fiber at the start of the iteration."""
    fiber = ctx.fiber
    config.journal.add("resolution", config.name, fiber.target == digest(fiber.committed))


async def _provide_db(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A pure provider: installs `DB` and nothing else."""
    _entered(ctx, config)
    config.journal.add("stage", config.name, ("provide", DB, "db"))
    ctx.set(DB, "db")
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _consume_db(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A pure consumer: declares `DB`, installs nothing."""
    _entered(ctx, config)
    config.journal.add("stage", config.name, ("read",))
    _ = ctx[DB]
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _cache_from_db(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A chain: depends on `DB`, provides `CACHE`."""
    _entered(ctx, config)
    value = f"cache:{ctx[DB]}"
    config.journal.add("stage", config.name, ("provide", CACHE, value))
    ctx.set(CACHE, value)
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _bus_from_db(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """One arm of the diamond: depends on `DB`, provides `BUS`."""
    _entered(ctx, config)
    value = f"bus:{ctx[DB]}"
    config.journal.add("stage", config.name, ("provide", BUS, value))
    ctx.set(BUS, value)
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _port_from_db(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """The other arm of the diamond: depends on `DB`, provides `PORT`."""
    _entered(ctx, config)
    value = len(ctx[DB])
    config.journal.add("stage", config.name, ("provide", PORT, value))
    ctx.set(PORT, value)
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _diamond_sink(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """The diamond's bottom: depends on both `BUS` and `PORT`, installs nothing."""
    _entered(ctx, config)
    config.journal.add("stage", config.name, ("read",))
    _ = ctx[BUS]
    _ = ctx[PORT]
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _child_noop(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A trivial child, instantiated by the self-instantiating parent below."""
    _entered(ctx, config)
    config.journal.add("stage", config.name, ("read",))
    yield _releasing(config)
    config.journal.add("finish", config.name)


_CHILD: Component[Script] = _written(_child_noop, name="child_noop")


async def _parent(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A parent that instantiates one child of its own (Algorithm 4, Definition 52).

    It yields its own release and nothing else: `ctx.use`'s inverse is the child's O-Retire,
    already on this fiber's accumulator, so a component that also retired the child would
    unwind it twice.

    It reports the **uid the runtime drew** for the child and the child's own declaration, which
    is §1.8b's third constraint read as an obligation on this journal: without the drawn name
    the calculus cannot compute that instantiation's inverse, and without the declaration it
    cannot write the O-Insert the instantiation *is*.
    """
    _entered(ctx, config)
    name = f"{config.name}/child"
    child = ctx.use(_CHILD, Script(name, config.ledger, config.journal))
    config.journal.add("declare", name, _CHILD.inject, _CHILD.provide)
    config.journal.add("born", name, child.uid)
    config.journal.add("stage", config.name, ("instantiate", name))
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _provide_ids(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A provider at the key that **declares** Definition 46's witness (`IDS`,
    `commutative=True`), the port being unable to check it (paper line 1461)."""
    _entered(ctx, config)
    value = config.ledger.live(config.name)
    config.journal.add("stage", config.name, ("provide", IDS, value))
    ctx.set(IDS, value)
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _provide_counter(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A provider at a key whose `≃_k` **forgets a monotone counter** (`COUNTER`, paper lines
    2416-2419), which is what makes `≃_K` and `==` disagree about a recovery at all."""
    _entered(ctx, config)
    value = config.ledger.live(config.name)
    config.journal.add("stage", config.name, ("provide", COUNTER, value))
    ctx.set(COUNTER, value)
    yield _releasing(config)
    config.journal.add("finish", config.name)


async def _two_stage(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """A **two-iteration** program: it provides `LEFT` and then takes a second step.

    It is in the set for one reason: `len(e_n) = 1` everywhere else, and L-Iter's premise is
    `len(remaining) > 1`, so without a component of two iterations no captured history holds an
    L-Iter at all and Lemma 59's row for it is never read. The provision is at the *first* of
    the two, so the L-Iter that takes it is one that writes a table - which is the case Table
    1's note adds and the one that makes the check bite.

    `LEFT` rather than `LOG`, because `LOG` is what `test_vestigial_entry_is_invisible` builds a
    ghost's provision out of and that entry has to claim a key nothing in this set provides.
    """
    _entered(ctx, config)
    config.journal.add("stage", config.name, ("provide", LEFT, "left"))
    ctx.set(LEFT, "left")
    yield _releasing(config)
    _resolution(ctx, config)
    await asyncio.sleep(0)
    config.journal.add("stage", config.name, ("read",))
    yield None
    _resolution(ctx, config)
    config.journal.add("finish", config.name)


async def _raises_on_second_iteration(ctx: Any, config: Script) -> AsyncIterator[Inverse | None]:
    """An iteration failure (§4.4): the first step yields a real inverse and the second raises,
    so the fiber settles INACTIVE carrying the error (R-G) rather than retrying - and the
    partial accumulator still runs, which is Corollary 69 holding along the Failure route."""
    _entered(ctx, config)
    config.journal.add("stage", config.name, ("read",))
    yield _releasing(config)
    _resolution(ctx, config)
    config.journal.add("raise", config.name)
    raise RuntimeError(f"{config.name} failed on its second iteration")


RECORDING: tuple[Component[Script], ...] = (
    _written(_provide_db, provide=(DB,), name="provide_db"),
    _written(_consume_db, inject=(DB,), name="consume_db"),
    _written(_cache_from_db, inject=(DB,), provide=(CACHE,), name="cache_from_db"),
    _written(_bus_from_db, inject=(DB,), provide=(BUS,), name="bus_from_db"),
    _written(_port_from_db, inject=(DB,), provide=(PORT,), name="port_from_db"),
    _written(_diamond_sink, inject=(BUS, PORT), name="diamond_sink"),
    _written(_parent, name="parent"),
    _written(_provide_ids, provide=(IDS,), name="provide_ids"),
    _written(_provide_counter, provide=(COUNTER,), name="provide_counter"),
    _written(_two_stage, provide=(LEFT,), name="two_stage"),
)
"""`CONFLUENT`'s shapes, journalling: total and never failing, so a history captured over them
is one Theorem 80, Lemma 79 and the static-load comparison are stated at.

No two of them provide one key, so the whole set instantiates at one realm without meeting
O-Insert's `∀m. p ∩ p_m = ∅` premise."""

RECORDING_FAILING: tuple[Component[Script], ...] = (
    *RECORDING,
    _written(_raises_on_second_iteration, name="raises_on_second_iteration"),
)
"""`RECORDING` plus a raising iteration.

A *bad inverse* has no counterpart here on purpose: §1.8's `Row.outcome` row restricts the
conformance comparison to **iteration** failures, the calculus modelling no recovery failure
(a `RecoveryFailed` is a host concern with no rule behind it), and `..._lifecycle.py` is where
that shape is asserted."""


# --- the projector --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Unwound:
    """One recovery as the runtime performed it, read when its last inverse ran."""

    uid: Uid
    taken: int
    """How many steps of the history had been taken."""

    store: Store
    """What the **live** store held."""

    midway: frozenset[Uid]
    """The other fibers whose recovery had begun and not ended, whose bindings the history's
    atomic L-Unload has withdrawn and the runtime may still hold."""


@dataclass(frozen=True, slots=True)
class Capture:
    """One live run as a `calculus` history, plus what the projector supplied itself."""

    trace: Trace
    inserted: tuple[tuple[int, Step], ...]
    """The repairs and the completion, each with **its index in `trace.steps`**: the L-Leave,
    L-Divert and L-Unload steps the shell took and does not expose (the module docstring says
    why each is unobservable).

    The index is carried because a `Step` is a value compared by its fields, so two identical
    repairs at one fiber are one object as far as `in` is concerned, and
    `test_shell_conforms_to_the_calculus` has to read `trace.writes` *across* each supplied step
    to assert that no repair installed a binding."""

    names: Mapping[str, Uid]
    """Each recording component's ledger name against the uid the runtime drew for it."""

    unwound: tuple[Unwound, ...]
    """Each recovery the runtime performed."""


@dataclass(slots=True)
class _Load:
    """One fiber's load, as the journal reports it."""

    stages: list[tuple[Any, ...]] = field(default_factory=list)
    finished: bool = False
    raised: bool = False


_RAISE = "raise"
"""The program token for the iteration that raises.

It is *in* the program rather than outside it because `L-Divert-Fail`'s premise is
`θ = LOADING`: a one-stage program whose single stage an L-Finish took is ACTIVE, and the raise
could then not be modelled at all. The raising iteration is a real iteration of `e_n` - the
engine's next `__anext__` - and it yields no triple, which is what an uninterpretable token says
to the calculus (it writes nothing and yields no inverse)."""

_READ = "read"
"""The program token for an iteration that only reads: the unit, writing nothing."""


def _loads_of(journal: Journal, /) -> dict[str, list[_Load]]:
    """Each component's loads, one per reported entry into its program.

    Keyed by **ledger name** rather than by uid, because a name is what the test asked for while
    a uid is what the runtime drew - and an instantiated child's uid is not known until its
    parent runs.
    """
    found: dict[str, list[_Load]] = {}
    for event in journal.events:
        match event:
            case ("enter", str() as name, _):
                found.setdefault(name, []).append(_Load())
            case ("stage", str() as name, payload) if name in found:
                found[name][-1].stages.append(payload)
            case ("finish", str() as name) if name in found:
                found[name][-1].finished = True
            case ("raise", str() as name) if name in found:
                found[name][-1].raised = True
            case _:
                pass
    return found


def _capture(journal: Journal, live: Mapping[Uid, FiberState], /) -> Capture:
    """Project one live run into a `calculus` history (§4.2 step 6, §1.8b's third constraint).

    `live` is the lifecycle tag each fiber ended the captured stretch at, and the completion
    pass may take a step only at a fiber that tag calls INACTIVE - so the projector cannot
    invent a transition the shell did not make. It is passed as a mapping rather than read off
    the `Runtime` so that a **prefix** of the journal can be projected against the tags that
    held at that point, which is what lets `test_shell_conforms_to_the_calculus` compare a
    non-empty store.

    Two passes. The first reads each component's program off what it reported performing - a
    `Stage("provide", …)` per provision, a `Stage("instantiate", spec=…, uid=<the uid the
    runtime drew>)` per instantiation, the unit for an iteration that only read - which is the
    obligation §1.8b puts on this projector by name. The second walks the journal in order,
    emitting the step each event is and repairing a blocked step with the tag writes the shell
    makes but does not expose.
    """
    loads = _loads_of(journal)
    uids: dict[str, Uid] = {}
    declared: dict[str, tuple[frozendict[Key[Any, Any], Any], frozenset[Key[Any, Any]]]] = {}
    for event in journal.events:
        match event:
            case ("declare", str() as name, inject, provide):
                declared[name] = (inject, provide)
            case ("use", str() as name, uid) | ("born", str() as name, uid):
                uids[name] = uid
            case _:
                pass

    def program(name: str, /) -> tuple[object, ...]:
        """The longest program `name` was observed running.

        The longest rather than the first, because `Row.apply` is written once with the fiber's
        entry (Lemma 59(5)) while a load cut short by an L-Divert reports fewer stages than the
        program holds. Every load's stages are a prefix of it, which is asserted here rather
        than assumed: a component whose two loads performed different stages would make one
        `apply` a fiction.
        """
        best: tuple[object, ...] = ()
        for load in loads.get(name, ()):
            built: list[object] = []
            for payload in load.stages:
                match payload:
                    case ("provide", key, value):
                        built.append(Stage("provide", key=key, value=value))
                    case ("instantiate", str() as child):
                        built.append(Stage("instantiate", spec=spec(child), uid=uids[child]))
                    case _:
                        built.append(_READ)
            if load.raised:
                built.append(_RAISE)
            tokens = tuple(built)
            assert tokens[: len(best)] == best[: len(tokens)], (
                f"{name} performed two different programs, so no single `apply` describes it"
            )
            if len(tokens) > len(best):
                best = tokens
        return best

    def spec(name: str, /) -> Spec:
        inject, provide = declared[name]
        return Spec(inject=inject, provide=provide, apply=program(name))

    state = State(fibers=frozendict(), next_uid=1)
    steps: list[Step] = []
    inserted: list[tuple[int, Step]] = []

    def perform(step: Step, /) -> None:
        nonlocal state
        steps.append(step)
        state = calculus.apply_step(state, step)

    def supply(step: Step, /) -> None:
        """Perform a step the projector supplied itself, recorded at its own index."""
        inserted.append((len(steps), step))
        perform(step)

    def repaired(step: Step, /) -> bool:
        """Take one tag write that the rules offer and the journal cannot show.

        Only the two alternatives whose `Ψ^t` is `idΓ`: an L-Leave, and the **aborting**
        L-Divert of paper line 1870. A landing L-Divert's `Ψ^t` is `pr₁ ∘ i`, which performs
        `remaining[0]` and so could install a provision the component never reported; the
        aborting alternative is also strictly *more* applicable than the landing one
        (`applicable` drops the premise on the iteration), so taking it alone loses no repair.

        The search runs over **every** fiber and not only `step.uid`, and that is forced rather
        than loose: an observed L-Unload at a dependent needs its own L-Leave, which needs the
        dependent's target to have turned, which needs its **provider** to have left `σ_γ`
        first - and the provider's own L-Leave is a tag write of exactly the kind this projector
        cannot see. Restricting the search to `step.uid` makes every such capture inadmissible
        (measured: 27 of the 46 cases). What keeps it honest is that a repair takes only a step
        the rules say *applies* at the state reached, and L-Leave applies only at an ACTIVE
        fiber whose target has already diverged from its committed view - a state Lemma 59(4)
        and Table 1 let the shell leave by L-Leave and by nothing else. So the repair is the
        forced step, not a chosen one.
        """
        for uid in (step.uid, *sorted(state.fibers)):
            for candidate in (Step("L-Leave", uid), Step("L-Divert", uid, False)):
                if calculus.applicable(state, candidate):
                    supply(candidate)
                    return True
        return False

    def take(step: Step, /) -> None:
        # One repair can expose the next - a provider's L-Leave is what turns its dependent's
        # target - so the walk is bounded by the registry rather than by a constant, which is
        # the length of the longest chain a single observed step can be blocked behind.
        for _ in range(2 * len(state.fibers) + 2):
            if calculus.applicable(state, step) or not repaired(step):
                break
        if not calculus.applicable(state, step):
            raise AssertionError(
                f"the captured history is not admissible at {step.rule}({step.uid}): no premise "
                f"is satisfied and no L-Leave or L-Divert unblocks it. Rows: "
                f"{dict(sorted((uid, row.state.name) for uid, row in state.fibers.items()))}"
            )
        perform(step)

    taken: dict[str, int] = {}
    entered: dict[str, int] = {}
    unwound: list[Unwound] = []
    midway: set[Uid] = set()

    def forward(name: str, /) -> None:
        """The step the next reported stage of `name` is.

        L-Iter while more than one iteration remains, and the last one either L-Finish or a
        landing L-Divert - the second where the load reported no end, which is the shell's
        guard failing at an iteration boundary (§2.5a, Algorithm 5 Line 15).

        `finished` is read off the load this stage belongs to - `entered[name]` counts the
        entries the walk has passed - and **not** off the component's last load: a fiber that
        loaded twice would otherwise have its first load's final stage projected as the second
        load's exit, turning a diversion into an L-Finish silently.
        """
        taken[name] = taken.get(name, 0) + 1
        remaining = len(program(name)) - (taken[name] - 1)
        finished = loads[name][entered[name] - 1].finished
        if remaining > 1:
            take(Step("L-Iter", uids[name]))
        else:
            take(Step("L-Finish" if finished else "L-Divert", uids[name]))

    for event in journal.events:
        match event:
            case ("use", str() as name, uid):
                take(Step("O-Insert", uid, insert=spec(name), parent=Root))
            case ("enter", str() as name, _):
                taken[name] = 0
                entered[name] = entered.get(name, 0) + 1
                take(Step("L-Begin", uids[name]))
            case ("stage", str() as name, _):
                forward(name)
            case ("raise", str() as name):
                taken[name] = taken.get(name, 0) + 1
                take(Step("L-Divert-Fail", uids[name], error="raised"))
            case ("retire", str() as name):
                take(Step("O-Retire", uids[name]))
            case ("inverse", str() as name):
                # Not a guard: one journalled inverse per episode is what makes an inverse
                # event an L-Unload, and every recording component yields exactly one. A
                # second one at a row already INACTIVE would produce no step and no complaint,
                # and the endpoint store is empty by then, so neither comparison in
                # `test_shell_conforms_to_the_calculus` would see the rule go missing.
                row = state.fibers.get(uids[name])
                assert row is not None, f"{name} ran an inverse at a fiber the history never held"
                assert row.state is not FiberState.INACTIVE, (
                    f"{name} ran a second journalled inverse inside one episode, so an L-Unload "
                    f"the capture needs has nowhere to go - give the component one inverse, or "
                    f"teach the projector which episode a repeated one closes"
                )
                take(Step("L-Unload", uids[name]))
                midway.add(uids[name])
            case ("unwound", str() as name, held):
                uid = uids[name]
                midway.discard(uid)
                unwound.append(Unwound(uid, len(steps), held, frozenset(midway)))
            case ("remove", str() as name):
                take(Step("O-Remove", uids[name]))
            case _:
                pass

    for _ in range(4 * len(state.fibers) + 4):
        if calculus.quiet(state):
            break
        for uid, row in sorted(state.fibers.items()):
            if row.state is FiberState.INACTIVE or live.get(uid) is not FiberState.INACTIVE:
                continue
            closing = next(
                (
                    candidate
                    for candidate in (
                        Step("L-Leave", uid),
                        Step("L-Divert", uid, False),
                        Step("L-Unload", uid),
                    )
                    if calculus.applicable(state, candidate)
                ),
                None,
            )
            if closing is not None:
                supply(closing)
                break
        else:
            break
    return Capture(
        trace=Trace(initial=State(fibers=frozendict(), next_uid=1), steps=tuple(steps)),
        inserted=tuple(inserted),
        names=dict(uids),
        unwound=tuple(unwound),
    )


@dataclass(frozen=True, slots=True)
class Recorded:
    """One seeded run of the recording catalogue, captured."""

    runtime: Runtime
    journal: Journal
    ledger: Ledger
    capture: Capture
    retired: tuple[str, ...]
    loaded: State
    """The live projection at the first quiescent point - everything issued, nothing retired
    yet - against which a capture of the journal's prefix is compared."""

    midpoint: int
    """How many journal events that point had reached."""


def _tags(state: State, /) -> Mapping[Uid, FiberState]:
    """The lifecycle tag per fiber, which is all the completion pass reads of a live run."""
    return {uid: row.state for uid, row in state.fibers.items()}


def _removable(runtime: Runtime, /) -> Fiber | None:
    """One row O-Remove's four premises hold of, or `None`.

    Children before parent, which is the `∀m. π_m ≠ n` premise: a parent is returned only once
    its children are gone, so a caller that loops reaches every removable row.
    """
    rows = tuple(runtime.rows())
    owned = {impl.fiber.uid for impl in runtime.store.values()}
    for fiber in rows:
        if not (fiber.retired and fiber.state is FiberState.INACTIVE and fiber.uid not in owned):
            continue
        if any(other.parent.fiber.uid == fiber.uid for other in rows if other.uid != fiber.uid):
            continue
        return _row(fiber)
    return None


async def _recorded(
    seed: int,
    /,
    *,
    components: tuple[Component[Script], ...] = RECORDING,
    retire: Callable[[random.Random, Sequence[str]], Sequence[str]],
    during: tuple[str, ...] = (),
    remove: bool = False,
) -> Recorded:
    """One seeded run of the recording catalogue, captured (§4.2 steps 3 and 6).

    The inputs are orchestration inputs alone - a `use` per component in a seeded order, the
    `during` names retired while the load is **still in flight**, then a `retire` of the names
    `retire` picks, then, where `remove` is set, an O-Remove of every row whose four premises
    hold - and the interleaving is varied by the number of `sleep(0)` turns between them.
    Nothing here asserts the order the lifecycle steps come out in; `_quiesce` is what every
    assertion is read after.

    `during` is what reaches **L-Divert**: a retirement issued before the composition has
    quiesced turns the target of a fiber that is still LOADING, and Algorithm 5 Line 15's guard
    then fails at an iteration boundary. A retirement taken after `_quiesce` cannot - every
    fiber is settled by then, so the rule the shell takes is L-Leave.
    """
    rng = random.Random(seed)
    runtime = Runtime()
    journal = Journal()
    ledger = Ledger()
    order = list(components)
    rng.shuffle(order)
    issued: dict[str, Fiber] = {}
    async with asyncio.timeout(PATIENCE):
        for entry in order:
            journal.add("declare", entry.name, entry.inject, entry.provide)
            fiber = _row(runtime.root.use(entry, Script(entry.name, ledger, journal)))
            journal.add("use", entry.name, fiber.uid)
            issued[entry.name] = fiber
            if entry.name in during:
                for _ in range(MID_LOAD_TURNS):
                    await asyncio.sleep(0)
                journal.add("retire", entry.name)
                fiber.retire()
            for _ in range(rng.randint(0, 2)):
                await asyncio.sleep(0)
    await _quiesce(runtime)
    loaded = _projected(runtime)
    midpoint = len(journal.events)
    drawn = {uid: name for name, uid in _drawn(journal).items()}
    picked = tuple(retire(rng, tuple(issued)))
    async with asyncio.timeout(PATIENCE):
        for name in picked:
            journal.add("retire", name)
            issued[name].retire()
            for _ in range(rng.randint(0, 2)):
                await asyncio.sleep(0)
    await _quiesce(runtime)
    if remove:
        while (going := _removable(runtime)) is not None:
            journal.add("remove", drawn[going.uid])
            runtime.remove(going)
        await _quiesce(runtime)
    return Recorded(
        runtime=runtime,
        journal=journal,
        ledger=ledger,
        capture=_capture(journal, _tags(_projected(runtime))),
        retired=picked,
        loaded=loaded,
        midpoint=midpoint,
    )


def _drawn(journal: Journal, /) -> Mapping[str, Uid]:
    """Each reported name against the uid the runtime drew for it."""
    found: dict[str, Uid] = {}
    for event in journal.events:
        match event:
            case ("use", str() as name, uid) | ("born", str() as name, uid):
                found[name] = uid
            case _:
                pass
    return found


def _some(rng: random.Random, names: Sequence[str], /) -> Sequence[str]:
    """A seeded subset of the issued names, in a seeded order - §4.2 step 3's retirements."""
    picked = [name for name in names if rng.random() < 0.5]
    rng.shuffle(picked)
    return picked


def _all(rng: random.Random, names: Sequence[str], /) -> Sequence[str]:
    """Every issued name, in a seeded order: §4.2 step 4's "once more after everything
    retires"."""
    picked = list(names)
    rng.shuffle(picked)
    return picked


def _only(*wanted: str) -> Callable[[random.Random, Sequence[str]], Sequence[str]]:
    """Retire exactly these, for a property whose hypotheses fix which episodes may close."""

    def pick(rng: random.Random, names: Sequence[str], /) -> Sequence[str]:
        return tuple(name for name in names if name in wanted)

    return pick


def _lifecycle_steps(capture: Capture, uid: Uid, /) -> tuple[Step, ...]:
    """The steps of one fiber that are not orchestration - Theorem 73(2)'s `S(n)`."""
    return tuple(
        step
        for step in capture.trace.steps
        if step.uid == uid and step.rule not in ("O-Insert", "O-Retire", "O-Remove")
    )


def _closed(capture: Capture, uid: Uid, /) -> tuple[Episode, ...]:
    """One fiber's closed episodes."""
    return tuple(episode for episode in trace.episodes(capture.trace, uid) if episode.end is not None)


def _instantiating(state: State, /) -> frozenset[Uid]:
    """The fibers whose program instantiates, the ones Theorem 68's hypothesis excludes."""
    return frozenset(
        uid
        for uid, row in state.fibers.items()
        if isinstance(row.apply, tuple)
        and any(isinstance(token, Stage) and token.kind == "instantiate" for token in row.apply)
    )


def _counterfactual(
    capture: Capture, reached: tuple[State, ...], uid: Uid, episode: Episode, upto: int, /
) -> State:
    """Eq. 55's right side: the state maps `Ψ^t` of the other fibers' steps in `[b, upto)`,
    composed and applied to `γ^b`.

    A state map has no premises, so this is defined at every window, where a `trace.replay`
    that omits `n` is not: omit a provider and a retained L-Begin of its dependent loses the
    premise it was taken under, although the theorem still reads the map. `Ψ^t` is the map of
    the step **as it was taken**, so the acting fiber's program and accumulator are read off
    `γ^t` and its table off the counterfactual; a lift whose key is gone writes nothing (paper
    section 3.2.1).

    Theorem 68 assumes no fiber `n` instantiates takes a step in the window (paper lines
    2361-2362), so callers leave the instantiating fibers out.
    """
    state = reached[episode.begin + 1]
    for t in range(episode.begin + 1, upto):
        step = capture.trace.steps[t]
        acting = reached[t].fibers.get(step.uid)
        if step.uid == uid or acting is None:
            continue
        held = state.fibers.get(step.uid)
        grafted = replace(acting, table=frozendict() if held is None else held.table)
        state = calculus.state_map(
            State(fibers=frozendict({**state.fibers, step.uid: grafted}), next_uid=state.next_uid), step
        )
    return state


def _holding(store: Store, /) -> State:
    """A live store as a state `store_equiv` can read: every binding in one row's table."""
    row = Row(
        inject=frozendict(),
        provide=frozenset(),
        apply=None,
        parent=Root,
        table=store,
        retired=False,
        state=FiberState.ACTIVE,
        remaining=(),
        accumulator=(),
        committed=frozendict(),
    )
    return State(fibers=frozendict({0: row}), next_uid=1)


# --- Definition 58, Lemma 59, Theorem 64: the per-step results --------------------------------


def _lemma59(before: State, after: State, step: Step, /) -> None:
    """Lemma 59(1-5) at one step, **per fiber** rather than per cell kind.

    `trace.writes` reports a `Cell(uid, kind)` and the subset check `{kind} <= table1(rule)` is
    the mechanical form §4.1 prescribes - but read with the uid dropped it accepts a write Lemma
    59 forbids, because the lemma is stated "for all fibers `m, n` present at `γ^t`" and Table
    1's fifth column names the fields of the fiber the step **acts on**. With the uid thrown
    away, an L-Finish at `n` that wrote `m`'s lifecycle tag, or an L-Iter at `n` that moved a
    key of `m`'s table outside `d_n`, both pass. So the inventory is split here:

    - at the acting fiber, `kind ∈ table1(rule)`, which is the mechanical check as prescribed;
    - at any other fiber, two cells, which are the two the lemma's own proof allows a `Ψ^t`
      outside `σ_n` (paper lines 2096-2098: "values at keys of `d_n` in the tables holding them,
      the domains unchanged, together with the entry an instantiation adds and the `τ` its
      inverse writes"). So `"table"`, with `dom(σ_m)` unchanged and the realms that moved
      holding keys of `d_n` alone; and `"retired"` at a fiber the acting one **instantiated**,
      written `⊥` to `⊤` by an L-Unload applying Definition 52's O-Retire inverse - which is the
      same write Table 1's note gives L-Unload's own row, read at the child it falls on;
    - clause (4) on its own, because `table1` cannot carry it: `"state"` is in L-Finish's,
      L-Divert's and L-Leave's rows, so a step of one of those that flipped `installed_m` would
      satisfy the subset check. `installed` may come into existence only at an L-Begin of that
      same fiber and cease only at an L-Unload of it;
    - clause (5)'s monotonicity of `τ`, likewise: `table1` permits the `"retired"` cell at
      O-Retire and at L-Unload, and that a write only ever moves `⊥` to `⊤` is a second claim.

    Clause (2) needs no assertion of its own once the split is per fiber: `"committed"` appears
    in L-Begin's row and L-Unload's and in no other, which is `ω` coming into existence and
    ceasing at exactly those two rules.
    """
    acting = before.fibers.get(step.uid)
    declared = frozenset(acting.inject) if acting is not None else frozenset()
    allowed = trace.table1(step.rule)
    for cell in trace.writes(before, after):
        if cell.uid == step.uid:
            assert cell.kind in allowed, (
                f"{step.rule} at fiber {step.uid} wrote {cell.kind!r}, which Table 1 does not give that rule"
            )
            continue
        assert cell.kind in ("table", "retired"), (
            f"{step.rule} at fiber {step.uid} wrote {cell.kind!r} of fiber {cell.uid}: Lemma "
            f"59 confines an `edit` to the acting fiber, and a `Ψ` to its own table, the values "
            f"of other tables at keys of `d_n`, and the `τ` an instantiation's inverse writes"
        )
        if cell.kind == "retired":
            assert (
                step.rule == "L-Unload"
                and before.fibers[cell.uid].parent == step.uid
                and after.fibers[cell.uid].retired
            ), (
                f"{step.rule} at fiber {step.uid} wrote the `τ` of fiber {cell.uid}, which is "
                f"not a child it instantiated or is not an L-Unload applying Definition 52's "
                f"O-Retire inverse at ⊤"
            )
            continue
        here, there = before.fibers[cell.uid].table, after.fibers[cell.uid].table
        assert frozenset(here) == frozenset(there), (
            f"{step.rule} at fiber {step.uid} changed `dom(σ)` of fiber {cell.uid}, which "
            f"Lemma 59(1) leaves untouched outside the acting fiber"
        )
        outside = {realm for realm in here if here[realm] != there[realm] and here[realm].key not in declared}
        assert not outside, (
            f"{step.rule} at fiber {step.uid} moved fiber {cell.uid}'s binding at a key outside "
            f"`d_{step.uid}`: {sorted(here[realm].key.name for realm in outside)}"
        )
    for uid in sorted(frozenset(before.fibers) & frozenset(after.fibers)):
        was, now = before.fibers[uid], after.fibers[uid]
        assert not (was.retired and not now.retired), (
            f"{step.rule} at fiber {step.uid} returned fiber {uid}'s `τ` to ⊥, and Lemma 59(5) "
            f"makes it monotone"
        )
        installed = (was.state is not FiberState.INACTIVE, now.state is not FiberState.INACTIVE)
        if installed[0] == installed[1]:
            continue
        expected = "L-Unload" if installed[0] else "L-Begin"
        assert (step.rule, step.uid) == (expected, uid), (
            f"{step.rule} at fiber {step.uid} flipped `installed` at fiber {uid} "
            f"({was.state.name} to {now.state.name}), which Lemma 59(4) gives {expected} alone"
        )


@pytest.mark.parametrize("seed", SEEDS)
async def test_step_factorization(seed: int) -> None:
    """**Definition 58**: `Ψ^t` and `edit^t` are functions of `(step, γ)` alone, and
    `apply_step` is `edit ∘ state_map` exactly.

    Read at every step of a captured history rather than at a hand-built one, so the claim is
    checked at the states a live run actually passed through. The two values that look like they
    are not functions of the pair, the inverse an iteration yields and the name an instantiation
    drew, are carried on the `Stage` itself.

    "A function of `(step, γ)` alone" is read against a **twin** - a structurally equal `State`
    and `Step` rebuilt field by field, so neither object is the one the trace holds. Asserting
    `state_map(γ, s) == state_map(γ, s)` instead, which an earlier draft of this test did, is
    true of any expression at all: it compares one call with a second call on the *same two
    objects* and so cannot separate a function of the pair's values from one reading their
    identity, their position in the trace, or a cache keyed on either. The twin can.
    """
    recorded = await _recorded(seed, retire=_some)
    reached = trace.states(recorded.capture.trace)
    assert recorded.capture.trace.steps, "the captured history has no steps"
    for index, step in enumerate(recorded.capture.trace.steps):
        state = reached[index]
        assert calculus.apply_step(state, step) == calculus.edit(calculus.state_map(state, step), step)
        assert calculus.apply_step(state, step) == reached[index + 1]
        twin = State(
            fibers=frozendict({uid: replace(row) for uid, row in state.fibers.items()}),
            next_uid=state.next_uid,
        )
        twin_step = replace(step)
        assert twin == state and twin is not state
        assert twin_step == step and twin_step is not step
        assert calculus.state_map(twin, twin_step) == calculus.state_map(state, step)
        assert calculus.edit(twin, twin_step) == calculus.edit(state, step)
        assert calculus.apply_step(twin, twin_step) == reached[index + 1]


@pytest.mark.parametrize("seed", SEEDS)
async def test_per_step_invariants(seed: int) -> None:
    """**Lemma 59(1-5)**, checked mechanically as `writes(γ^t, γ^{t+1}) ⊆ table1(rule)` after
    every step (paper lines 2070-2091).

    One check rather than five hand-written assertions, so a rule that grows a write is caught
    by Table 1 rather than by a reviewer - `_lemma59` is that check, and its docstring says
    which of the five clauses the subset test carries and which three it cannot.
    `L-Divert-Fail` is excluded because `NINE` excludes it: the lemma is stated over the nine
    proper.

    The inventory is read at **all nine**, which takes three deliberate parts of the run rather
    than falling out of a plain load: `two_stage`'s two iterations are what bring an L-Iter into
    a captured history at all, the O-Remove pass is what brings the rule `Runtime.remove`
    exists for, and retiring `two_stage` `MID_LOAD_TURNS` turns after its `use` - while it is
    suspended between its two stages - is what turns a target mid-load and so takes an
    L-Divert. The assertion is on the set of rules reached, so a shell change that moves any of
    those three windows fails here instead of quietly costing the suite a rule.

    **L-Divert is required of the *observed* steps and not merely of the history**, because the
    aborting L-Divert is also what a repair takes (`_capture.repaired`): read over every step
    the trace holds, "an L-Divert was reached" would be satisfied by the projector's own write
    and would say nothing about the shell, which is the whole claim `MID_LOAD_TURNS` makes.
    L-Leave gets no such reading, and cannot: it is unobservable by construction, a tag the
    shell writes inside `refresh` with no component boundary anywhere near it.
    """
    recorded = await _recorded(seed, retire=_all, remove=True, during=("two_stage",))
    reached = trace.states(recorded.capture.trace)
    supplied = {index for index, _ in recorded.capture.inserted}
    seen: set[str] = set()
    observed: set[str] = set()
    for index, step in enumerate(recorded.capture.trace.steps):
        if step.rule not in calculus.NINE:
            continue
        seen.add(step.rule)
        if index not in supplied:
            observed.add(step.rule)
        _lemma59(reached[index], reached[index + 1], step)
    assert frozenset(calculus.NINE) <= seen, (
        f"the inventory was not read at {sorted(set(calculus.NINE) - seen)}"
    )
    assert "L-Divert" in observed, (
        "no L-Divert was *observed* - only supplied as a repair - so the mid-load window "
        f"`MID_LOAD_TURNS` describes has moved (see its docstring). Observed: {sorted(observed)}"
    )


@pytest.mark.parametrize("seed", SEEDS)
async def test_preservation(seed: int) -> None:
    """**Theorem 64** (preservation): well-formedness holds after **every** step, not only at
    quiescence.

    Definition 63's four clauses, at a failed row included - which needs no exemption and must
    not be given one (§1.8): `target` appears in no clause, and clauses (3) and (4) are guarded
    by `installed_n`, false for an INACTIVE fiber.
    """
    recorded = await _recorded(seed, components=RECORDING_FAILING, retire=_some)
    assert any(step.rule == "L-Divert-Fail" for step in recorded.capture.trace.steps), (
        "the captured history holds no failure, so this does not read Theorem 64 at a failed row"
    )
    for index, state in enumerate(trace.states(recorded.capture.trace)):
        assert calculus.well_formed(state), f"the state after {index} steps is not well formed"


def test_the_per_step_check_discriminates() -> None:
    """`_lemma59` rejects each of the three writes the kind-only subset test lets through.

    The check added above is the one assertion in this file whose *absence* is invisible - a
    suite that reads Lemma 59 with the uid dropped passes every run of the shell as it stands,
    because nothing in the port writes across a fiber boundary. So the discrimination is
    asserted directly, against hand-built state pairs: without this, a later change that
    weakened `_lemma59` back to `{kind} <= table1(rule)` would cost the suite three clauses and
    no test would say so.
    """

    def rows(**tags: tuple[FiberState, bool]) -> State:
        """A `State` from `fN=(θ, τ)` pairs, every row carrying a committed view.

        A view at every row, INACTIVE ones included, so that only the cell each case is about
        moves: letting `committed` fall away with the tag would make every case below fail on
        clause (2) instead of on the clause it is written for.
        """
        return State(
            fibers=frozendict(
                {
                    int(name[1:]): Row(
                        inject=frozendict(),
                        provide=frozenset(),
                        apply=(),
                        parent=Root,
                        table=frozendict(),
                        retired=retired,
                        state=state,
                        remaining=(),
                        accumulator=(),
                        committed=frozendict(),
                    )
                    for name, (state, retired) in tags.items()
                }
            ),
            next_uid=10,
        )

    two = (FiberState.ACTIVE, False)
    # A step at fiber 1 that writes fiber 2's lifecycle tag: clause (1), the cross-fiber cell.
    with pytest.raises(AssertionError, match="confines an `edit` to the acting fiber"):
        _lemma59(
            rows(f1=two, f2=two),
            rows(f1=two, f2=(FiberState.UNLOADING, False)),
            Step("L-Leave", 1),
        )
    # An L-Finish that takes its own fiber out of `installed`: clause (4). `"state"` is in
    # L-Finish's Table 1 row, so the kind-only subset test accepts this one.
    with pytest.raises(AssertionError, match="flipped `installed`"):
        _lemma59(rows(f1=two), rows(f1=(FiberState.INACTIVE, False)), Step("L-Finish", 1))
    # An L-Unload that returns its own `τ` to ⊥: clause (5). `"retired"` is in L-Unload's row.
    with pytest.raises(AssertionError, match="`τ` to ⊥"):
        _lemma59(
            rows(f1=(FiberState.UNLOADING, True)),
            rows(f1=(FiberState.INACTIVE, False)),
            Step("L-Unload", 1),
        )
    # A step moving its own `ω` under a rule whose Table 1 row does not carry `"committed"`:
    # clause (2) (§10.7). The docstring says the per-fiber split carries that clause because
    # `"committed"` appears in L-Begin's row and L-Unload's and in no other - which is a claim
    # about the write inventory, and a `writes ⊆ table1(rule)` assertion cannot fail when its
    # left side shrinks. So the column is held to the same standard as clauses (1), (4) and
    # (5): deleting `"committed"` from `trace._cells` makes this case stop raising.
    runtime = Runtime()
    view = frozendict({DB: Impl(DB, "db", runtime.root.fiber, runtime.root)})
    uncommitted = rows(f1=two)
    recommitted = State(
        fibers=frozendict({1: replace(uncommitted.fibers[1], committed=view)}),
        next_uid=uncommitted.next_uid,
    )
    assert trace.writes(uncommitted, recommitted) == frozenset({trace.Cell(uid=1, kind="committed")})
    assert "committed" not in trace.table1("L-Leave")
    with pytest.raises(AssertionError, match="which Table 1 does not give that rule"):
        _lemma59(uncommitted, recommitted, Step("L-Leave", 1))

    # And it accepts the steps it is meant to: an L-Leave writing its own tag, and an L-Unload
    # writing the `τ` of a child it instantiated (Definition 52's inverse).
    _lemma59(rows(f1=two, f2=two), rows(f1=(FiberState.UNLOADING, False), f2=two), Step("L-Leave", 1))
    parent = rows(f1=(FiberState.UNLOADING, False), f2=two)
    child = State(
        fibers=frozendict(
            {
                1: replace(parent.fibers[1], state=FiberState.INACTIVE),
                2: replace(parent.fibers[2], parent=1, retired=True),
            }
        ),
        next_uid=parent.next_uid,
    )
    _lemma59(
        State(
            fibers=frozendict({1: parent.fibers[1], 2: replace(parent.fibers[2], parent=1)}),
            next_uid=parent.next_uid,
        ),
        child,
        Step("L-Unload", 1),
    )


# --- Theorems 70 and 71: ordering and resolution coherence, over whole histories ---------------
# §4.1 states both against the live runtime (`..._ordering.py`), where one scenario is built to
# exhibit them. §4's file table assigns them here as well, and what this file can add is the
# reading over *captured* histories: the same two claims as properties of every episode a seeded
# random run produced, rather than of one constructed overlap.


def _all_episodes(capture: Capture, /) -> tuple[tuple[str, Uid, Episode], ...]:
    """Every episode of every fiber the capture names, closed or still open."""
    return tuple(
        (name, uid, episode)
        for name, uid in sorted(capture.names.items())
        for episode in trace.episodes(capture.trace, uid)
    )


def _span(episode: Episode, steps: int, /) -> range:
    """The state indices throughout which `installed_n` holds (`Episode`'s own docstring)."""
    return range(episode.begin + 1, (episode.end if episode.end is not None else steps - 1) + 1)


@pytest.mark.parametrize("seed", SEEDS)
async def test_ordering_brackets_every_episode(seed: int) -> None:
    """**Theorem 70**, over a captured history: no fiber is installed without its environment,
    its provider's episode **strictly brackets** its own, and the binding it reads does not move
    for as long as it is loaded - its own teardown included.

    Three claims, each read at every episode of every fiber a seeded run produced rather than at
    one constructed overlap (which is `..._ordering.py::test_ordering`'s job):

    1. every key of `d_n` is in `ω_n` throughout the episode, and `ω_n` does not move - which is
       what "reads the same bindings" means and is also why Algorithm 6 resolves through
       `committed` and never through the live store;
    2. the provider named in `ω_n` is **installed** at every state of `n`'s episode, teardown
       included: the dependency stays readable while the provider is UNLOADING. Whether that
       overlap *occurs* is the seed's business - it does on two of the three (measured: 24 and 6
       such states against none on seed 7) - so the live reading of it is
       `..._ordering.py::test_dependency_readable_during_teardown` and what this clause adds is
       that it holds of every episode wherever it falls;
    3. that provider has an episode of its own with `b_m < b_n` and `e_n < e_m` - strict at both
       ends, an open episode counting as unbounded above. This is the clause that fails if the
       drain of Algorithm 5 Line 25 ever lets a provider finish unloading first, and strictness
       is load-bearing rather than decorative: the tightest margin a seed here produces is one
       step (measured on seed 11).
    """
    recorded = await _recorded(seed, retire=_all)
    reached = trace.states(recorded.capture.trace)
    spans: dict[Uid, list[Episode]] = {}
    for _, uid, episode in _all_episodes(recorded.capture):
        spans.setdefault(uid, []).append(episode)
    checked = 0
    for name, uid, episode in _all_episodes(recorded.capture):
        window = _span(episode, len(reached))
        views = [reached[index].fibers[uid].committed for index in window]
        assert all(view == views[0] for view in views), (
            f"{name}'s committed view moved inside its episode, so Theorem 70's same-bindings clause fails"
        )
        view = views[0]
        assert view is not None and frozenset(view) == frozenset(reached[window[0]].fibers[uid].inject)
        for key, impl in view.items():
            provider = impl.fiber.uid
            for index in window:
                row = reached[index].fibers.get(provider)
                assert row is not None and row.state is not FiberState.INACTIVE, (
                    f"{name} is installed at state {index} while its provider of {key.name} "
                    f"(fiber {provider}) is not: Theorem 70's bracketing is broken"
                )
            outer = [
                other
                for other in spans.get(provider, ())
                if other.begin < episode.begin
                and (other.end is None or episode.end is None or other.end > episode.end)
            ]
            assert outer, (
                f"{name}'s episode {episode.begin}..{episode.end} is not strictly bracketed by "
                f"an episode of its provider of {key.name} (fiber {provider}): "
                f"{[(other.begin, other.end) for other in spans.get(provider, ())]}"
            )
            checked += 1
    assert checked, "no captured episode declares a key, so Theorem 70 would be vacuous here"


@pytest.mark.parametrize("seed", SEEDS)
async def test_resolution_coherence_over_histories(seed: int) -> None:
    """**Theorem 71**, over a captured history: LOADING is one contiguous, never-re-entered
    initial span of each episode, against one fixed `ω`, with exactly two exits.

    Read as a monotone rank over the episode's own tags - LOADING, then ACTIVE, then UNLOADING,
    none of them revisited - which is the whole of the theorem in one pass: contiguity is the
    run of LOADING at the front, "never re-entered" is the monotonicity, and "exactly two exits"
    is that the step leaving the last LOADING state is an L-Finish (to ACTIVE) or a diverting
    one (to UNLOADING) and no other rule. `L-Divert-Fail` counts as the second exit, being
    "L-Divert with the premise on the target view dropped" (§1.8).

    The run over `RECORDING_FAILING` is what brings a failed fiber into the claim: a raise
    leaves LOADING by the diverting exit like any other abort, so the theorem holds of it and
    needs no special case - which is the same point R-G makes about `well_formed`.

    Eq. 58 itself - every iteration runs with `target = ω` - is read off the **runtime**, at the
    start of each iteration (`_resolution`): the history alone cannot say it, its projector
    taking only steps the rules admit. `two_stage` is retired while still `LOADING`, so the run
    holds a transition whose target moves between two of its iterations.

    One thing an integrator should not have to rederive: an exit of `"L-Divert"` can be a step
    the projector **supplied** rather than one the journal showed. The two_stage diversion is
    observed (`_capture.forward`, a load that reported no end); the per-episode check admits a
    supplied one, correctly: a repair is a real step of the rules.
    """
    recorded = await _recorded(seed, components=RECORDING_FAILING, retire=_some, during=("two_stage",))
    iterations = [event for event in recorded.journal.events if event[0] == "resolution"]
    assert all(event[2] for event in iterations), (
        f"an iteration ran against a resolution its episode had not committed to: {iterations}"
    )
    reached = trace.states(recorded.capture.trace)
    rank = {FiberState.LOADING: 0, FiberState.ACTIVE: 1, FiberState.UNLOADING: 2}
    exits = {"L-Finish", "L-Divert", "L-Divert-Fail"}
    seen_exits: set[str] = set()
    for name, uid, episode in _all_episodes(recorded.capture):
        window = _span(episode, len(reached))
        tags = [reached[index].fibers[uid].state for index in window]
        assert tags[0] is FiberState.LOADING, (
            f"{name}'s episode opens at {tags[0].name}, and an episode opens at the L-Begin that "
            f"enters LOADING"
        )
        ranks = [rank[tag] for tag in tags]
        assert ranks == sorted(ranks), (
            f"{name}'s episode re-entered a lifecycle state: {[tag.name for tag in tags]}"
        )
        loading = sum(1 for tag in tags if tag is FiberState.LOADING)
        if loading < len(tags):
            leaving = recorded.capture.trace.steps[window[0] + loading - 1]
            assert leaving.uid == uid and leaving.rule in exits, (
                f"{name} left LOADING by {leaving.rule} at fiber {leaving.uid}, and Theorem 71 "
                f"gives exactly two exits: an L-Finish or a diverting one"
            )
            seen_exits.add(leaving.rule)
    assert {"L-Finish", "L-Divert", "L-Divert-Fail"} <= seen_exits, (
        f"the captured history does not read every one of Theorem 71's exits: {sorted(seen_exits)}"
    )


# --- Lemmas 60-62: what the rules cannot see -------------------------------------------------


def _counter_moved(state: State, value: int, /) -> State:
    """`state` with every `COUNTER` binding at another value: `≃`-related, `==`-unequal.

    `COUNTER`'s `≃_k` forgets its value (paper lines 2416-2419, "a monotone allocator is not
    rewound"), so this is the one way a suite can build a genuinely `≃`-related state out of a
    captured one rather than comparing a state with itself.
    """
    return State(
        fibers=frozendict(
            {
                uid: replace(
                    row,
                    table=frozendict(
                        {
                            realm: (replace(impl, value=value) if impl.key == COUNTER else impl)
                            for realm, impl in row.table.items()
                        }
                    ),
                )
                for uid, row in state.fibers.items()
            }
        ),
        next_uid=state.next_uid,
    )


@pytest.mark.parametrize("seed", SEEDS)
async def test_equivalence_invariance(seed: int) -> None:
    """**Lemma 60** (`≃`-invariance): a rule applies at `γ` acting on `n` iff it applies at a
    `γ' ≃ γ`, and the two applications reach states again related by `≃`.

    The `γ'` is built at the one key whose `≃_k` forgets its value, so it is `≃`-related and
    **not** `==`-equal - asserted, because without that this would be a state compared with
    itself and the lemma would be read at identity rather than at the relation the paper states.
    """
    recorded = await _recorded(seed, retire=_some)
    variants = [
        (index, state, _counter_moved(state, 10_000 + index))
        for index, state in enumerate(trace.states(recorded.capture.trace))
        if any(impl.key == COUNTER for row in state.fibers.values() for impl in row.table.values())
    ]
    assert variants, "no captured state binds COUNTER, so Lemma 60 would be vacuous here"
    for index, state, variant in variants:
        assert calculus.state_equiv(state, variant, EQ), f"the variant at {index} is not ≃-related"
        assert not calculus.state_equiv(state, variant, STRICT), (
            "the variant is `==`-equal as well, so this asserts nothing about ≃"
        )
        for uid in state.fibers:
            for rule in calculus.NINE:
                step = Step(rule, uid, insert=Spec())
                assert calculus.applicable(state, step) == calculus.applicable(variant, step), (
                    f"{rule} at {uid} is applicable at one of two ≃-related states only"
                )
                if calculus.applicable(state, step):
                    assert calculus.state_equiv(
                        calculus.apply_step(state, step), calculus.apply_step(variant, step), EQ
                    )


@pytest.mark.parametrize("seed", SEEDS)
async def test_uid_renaming_commutes(seed: int) -> None:
    """**Lemma 61** (equivariance): renaming the fibers commutes with taking a step.

    `calculus.rename` is the renaming as an *operation*, so the lemma is a computation rather
    than an assertion, and Theorem 80's "up to a uid renaming" has something to be read against.
    Its injectivity requirement is checked here too, because §1.8b makes pre-filtering the
    caller's job: a mapping that sends two names to one drops a row silently, which is the one
    failure mode a `≃` comparison afterwards cannot see.
    """
    recorded = await _recorded(seed, retire=_some)
    shift = 1000
    for index, state in enumerate(trace.states(recorded.capture.trace)):
        if not state.fibers:
            continue
        bijection = {uid: uid + shift for uid in state.fibers}
        moved = calculus.rename(state, bijection)
        assert frozenset(moved.fibers) == frozenset(bijection.values())
        for uid in state.fibers:
            for rule in calculus.NINE:
                if rule == "O-Insert":
                    continue
                here = Step(rule, uid)
                there = Step(rule, uid + shift)
                assert calculus.applicable(state, here) == calculus.applicable(moved, there), (
                    f"{rule} at {uid} survives the renaming at state {index} only one way"
                )
                if calculus.applicable(state, here):
                    assert calculus.state_equiv(
                        calculus.rename(calculus.apply_step(state, here), bijection),
                        calculus.apply_step(moved, there),
                        EQ,
                    )
    end = trace.states(recorded.capture.trace)[-1]
    assert len(end.fibers) > 1
    collision = dict.fromkeys(end.fibers, min(end.fibers))
    with pytest.raises(ValueError, match="injective"):
        calculus.rename(end, collision)


@pytest.mark.parametrize("seed", SEEDS)
async def test_vestigial_entry_is_invisible(seed: int) -> None:
    """**Lemma 62** (vestigial entries): a retired, INACTIVE, empty-tabled, childless entry is
    invisible to every premise and every projection - **except** to an O-Insert drawing its name
    or claiming a key of its provision, which is clause (2) and is why `Runtime.remove` exists.

    `LOG` is the provision, because no component of `RECORDING` claims it: a vestigial entry
    claiming a key something else provides would be a state no O-Insert ever reached.
    """
    recorded = await _recorded(seed, retire=_all)
    end = trace.states(recorded.capture.trace)[-1]
    ghost = max(end.fibers, default=0) + 1
    haunted = State(
        fibers=frozendict(
            {
                **end.fibers,
                ghost: Row(
                    inject=frozendict(),
                    provide=frozenset({LOG}),
                    apply=(),
                    parent=Root,
                    table=frozendict(),
                    retired=True,
                    state=FiberState.INACTIVE,
                    remaining=(),
                    accumulator=(),
                    committed=None,
                ),
            }
        ),
        next_uid=ghost + 1,
    )
    assert ghost in calculus.vestigial(haunted)
    assert calculus.quiet(haunted) == calculus.quiet(end)
    assert calculus.enabled(haunted) == calculus.enabled(end)
    assert calculus.store_equiv(haunted, end, EQ)
    assert calculus.sigma(haunted) == calculus.sigma(end)
    assert calculus.support(haunted) == calculus.support(end)
    assert calculus.active_set(haunted) == calculus.active_set(end)
    # Clause (2): the two premises a vestigial entry is still visible to.
    assert not calculus.applicable(haunted, Step("O-Insert", ghost, insert=Spec()))
    claiming = Spec(provide=frozenset({LOG}))
    assert calculus.applicable(end, Step("O-Insert", ghost, insert=claiming))
    assert not calculus.applicable(haunted, Step("O-Insert", ghost + 1, insert=claiming))


# --- Definition 65, Lemma 66: independence ---------------------------------------------------


def _entangled(one: Row, other: Row, /) -> bool:
    """Definition 65's entanglement: `p_m ∩ (d_n ∪ p_n) ≠ ∅` or the same the other way."""
    return bool(
        one.provide & (frozenset(other.inject) | other.provide)
        or other.provide & (frozenset(one.inject) | one.provide)
    )


def _operation_keys(row: Row, /) -> frozenset[Key[Any, Any]]:
    """The keys at which this fiber's program performs **operations** of `𝒜_k`.

    Empty for everything the port can run, and that is the port's own shape rather than an
    oversight: Definition 29's lift ships as `coeffects.apply_operation` and **no `Context`
    method invokes it** (X-9), so no component performs an operation at all. The README's "What
    is not here" carries that as a standing author obligation; here it is what makes Lemma 66's
    second disjunct hold of every pair.
    """
    program = row.apply if isinstance(row.apply, tuple) else ()
    return frozenset(
        token.key
        for token in program
        if isinstance(token, Stage) and token.kind == "operate" and token.key is not None
    )


def _pairwise_independent(one: Row, other: Row, /) -> bool:
    """Definition 65's disjunction, which comes to one test for these programs.

    Entangled, the pair needs every key both operate at to be commutative. Not entangled, it has
    to be independent in Definition 42's sense, and Theorem 47 gives that from disjoint
    provisions and declarations **and** the same commutativity at the shared operation keys
    (two consumers of one provider's key are not entangled, and do not commute by being so).
    """
    return all(key.commutative for key in _operation_keys(one) & _operation_keys(other))


@pytest.mark.parametrize("seed", SEEDS)
async def test_independence_is_free(seed: int) -> None:
    """**Definition 65 / Lemma 66**: every sequence of steps is pairwise independent, because
    the paradigm supplies both disjuncts.

    Over a captured history the second disjunct is what settles the entangled pairs, and it
    settles them *vacuously*: no component performs a coeffect operation, because the port
    ships Definition 29's lift and no `Context` method that invokes it. So the assertion would
    pass against a predicate that said nothing, and the second half of this test is what stops
    it: the same predicate **discriminates** between two fibers operating on a non-commutative
    key and two operating on `IDS`, which carries Definition 46's declared witness.
    """
    recorded = await _recorded(seed, retire=_some)
    end = trace.states(recorded.capture.trace)[-1]
    rows = tuple(end.fibers.items())
    entangled = [
        (left, right)
        for index, (left, one) in enumerate(rows)
        for right, other in rows[index + 1 :]
        if _entangled(one, other)
    ]
    assert entangled, "no captured pair is entangled, so Lemma 66's second disjunct is untested"
    assert not any(_operation_keys(row) for row in end.fibers.values()), (
        "a captured row performs a coeffect operation, so Lemma 66's second disjunct is no "
        "longer vacuous over a run of this port and this test must read it rather than note it "
        "- which is what landing X-9 (`ctx.perform`) would mean for this file"
    )
    for index, (left, one) in enumerate(rows):
        for right, other in rows[index + 1 :]:
            assert _pairwise_independent(one, other), f"fibers {left} and {right} are not independent"

    def operating(key: Key[Any, Any], /) -> Row:
        return Row(
            inject=frozendict({key: None}),
            provide=frozenset({key}),
            apply=(Stage("operate", key=key, value=1, restore=0),),
            parent=Root,
            table=frozendict(),
            retired=False,
            state=FiberState.INACTIVE,
            remaining=(),
            accumulator=(),
            committed=None,
        )

    def consuming(key: Key[Any, Any], /) -> Row:
        return dataclasses.replace(operating(key), provide=frozenset())

    assert not DB.commutative
    assert IDS.commutative
    assert not _pairwise_independent(operating(DB), operating(DB))
    assert _pairwise_independent(operating(IDS), operating(IDS))
    # Two consumers of a key a third fiber provides are not entangled, and Theorem 47 still
    # needs the key commutative for them to be independent.
    assert not _entangled(consuming(DB), consuming(DB))
    assert not _pairwise_independent(consuming(DB), consuming(DB))
    assert _pairwise_independent(consuming(IDS), consuming(IDS))


# --- Theorem 68, Corollary 69: recovery ------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
async def test_recovery_exactness(seed: int) -> None:
    """**Theorem 68**: applying `n`'s accumulator at `γ^u` leaves every fiber's table where the
    intervening steps of the other fibers would have left it from `γ^b` (eq. 55).

    The counterfactual is `_counterfactual`, and the left side is `n`'s accumulator applied at
    `γ^u` - `apply_step` with an L-Unload, which is total in `(state, step)` precisely so that a
    step can be evaluated away from the state it was taken at (paper lines 2023-2024). The
    comparison is `≃_K`: the theorem puts the control fields outside it. Every window of every
    closed episode is read, providers' included, apart from a fiber that instantiates, which is
    the theorem's own hypothesis (paper lines 2361-2362).

    That reads the calculus alone, so it is read a second time against the runtime: at each
    recovery the runtime performed, the **live** store is the counterfactual too. A runtime that
    dropped, truncated or reordered an accumulator fails there.
    """
    recorded = await _recorded(seed, retire=_all)
    capture = recorded.capture
    reached = trace.states(capture.trace)
    instantiating = _instantiating(reached[-1])
    checked: set[str] = set()
    live: set[str] = set()
    intervening = 0
    entangled = 0
    for name, uid in sorted(capture.names.items()):
        if uid in instantiating:
            continue
        provides = reached[-1].fibers[uid].provide
        dependents = {other for other, row in reached[-1].fibers.items() if provides & frozenset(row.inject)}
        reads = tuple(read for read in capture.unwound if read.uid == uid)
        closed = _closed(capture, uid)
        assert len(reads) == len(closed), (
            f"fiber {uid} closed {len(closed)} episodes and the runtime ran its last inverse "
            f"{len(reads)} times, so a recovery did not apply the whole accumulator"
        )
        for episode, read in zip(closed, reads, strict=True):
            assert episode.end is not None
            for moment in range(episode.begin + 1, episode.end + 1):
                counterfactual = _counterfactual(capture, reached, uid, episode, moment)
                recovered = calculus.apply_step(reached[moment], Step("L-Unload", uid))
                assert calculus.store_equiv(recovered, counterfactual, EQ), (
                    f"fiber {uid}'s accumulator at step {moment} does not recover the "
                    f"counterfactual: {_values(recovered)} against {_values(counterfactual)}"
                )
                checked.add(name)
                between = capture.trace.steps[episode.begin + 1 : moment]
                intervening += sum(1 for step in between if step.uid != uid)
                entangled += any(step.rule == "L-Begin" and step.uid in dependents for step in between)
            expected = _counterfactual(capture, reached, uid, episode, read.taken)
            settled = frozenset(
                key
                for other, row in reached[-1].fibers.items()
                if other not in read.midway
                for key in row.provide
            )
            assert calculus.store_equiv_at(_holding(read.store), expected, settled, EQ), (
                f"the live store after fiber {uid}'s recovery is not the counterfactual: "
                f"{_values(_holding(read.store))} against {_values(expected)}"
            )
            live.add(name)
    closing = {name for name, uid in capture.names.items() if uid not in instantiating}
    assert checked == closing, f"eq. 55 was not read at {sorted(closing - checked)}"
    assert live == closing, f"the runtime's recovery was not read at {sorted(closing - live)}"
    # eq. 55's content is that the *other* fibers' intervening steps land where the accumulator
    # leaves them, so a run of windows that held no step of another fiber would be the identity
    # read many times.
    assert intervening, "no window read held a step of another fiber, so eq. 55 reduced to `γ^b ≃ γ^b`"
    # Lemma 67(1) and (3)'s case: a dependent began inside its provider's episode, where the
    # history without the provider is not a history of the rules and only the state maps speak.
    assert entangled, "eq. 55 was never read across a dependent's L-Begin"


@pytest.mark.parametrize("seed", SEEDS)
async def test_terminal_recovery_empties_the_table(seed: int) -> None:
    """**Corollary 69** (terminal recovery): `γ^{u+1} ≃_K` the same counterfactual, and in
    particular the fiber's table is empty - the premise an O-Remove carries.

    The ledger is the second reading of the same claim: over `RECORDING`, which is total and
    never failing, every acquire is released once a history has retired everything, so a leaked
    inverse is visible as an imbalance. It is read **after** `_quiesce`, which awaits `idle()`
    as well as `settle()`: an armed effect iterator is not a counted transition, so the ledger
    is not stable at a `settle()` alone (§4.2 step 4).
    """
    recorded = await _recorded(seed, retire=_all)
    reached = trace.states(recorded.capture.trace)
    instantiating = _instantiating(reached[-1])
    closed = 0
    compared: set[str] = set()
    for name, uid in sorted(recorded.capture.names.items()):
        for episode in _closed(recorded.capture, uid):
            assert episode.end is not None
            end = reached[episode.end + 1]
            assert not end.fibers[uid].table, f"fiber {uid}'s table is not empty after its L-Unload"
            closed += 1
            if uid in instantiating:
                continue
            counterfactual = _counterfactual(recorded.capture, reached, uid, episode, episode.end)
            assert calculus.store_equiv(end, counterfactual, EQ), (
                f"fiber {uid}'s final state is not the counterfactual: {_values(end)} against "
                f"{_values(counterfactual)}"
            )
            compared.add(name)
    assert closed == len(recorded.capture.names), "a fiber's episode did not close"
    closing = {name for name, uid in recorded.capture.names.items() if uid not in instantiating}
    assert compared == closing, f"eq. 56 was not read at {sorted(closing - compared)}"
    assert all(fiber.state is FiberState.INACTIVE for fiber in recorded.runtime.rows())
    assert recorded.ledger.balanced(), (
        f"the ledger is not balanced after everything retired: "
        f"{ {name: recorded.ledger.live(name) for name in recorded.ledger.acquired} }"
    )
    assert not recorded.runtime.store, "the live store still holds a binding"


# --- Theorem 73: progress --------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
async def test_no_deadlock(seed: int) -> None:
    """**Theorem 73(1)**: `¬quiet(γ)` implies that some lifecycle rule applies, and the walk
    that takes them reaches a quiescent state without revisiting one.

    Both directions are asserted, which is what §1.8's L-Begin amendment buys: a quiescent state
    offers **no** lifecycle step, a failed fiber included, so `quiet(γ)` and `enabled(γ) == ()`
    are one fact read two ways. The walk is driven from the captured history's own states, so
    the rules are searched from states a live run reached rather than from hand-built ones.
    """
    recorded = await _recorded(seed, components=RECORDING_FAILING, retire=_some)
    rng = random.Random(seed)
    reached = trace.states(recorded.capture.trace)
    for index, state in enumerate(reached):
        assert calculus.quiet(state) == (calculus.enabled(state) == ()), (
            f"the state after {index} steps is quiet={calculus.quiet(state)} while "
            f"{len(calculus.enabled(state))} lifecycle rules apply"
        )
    walked = 0
    for state in reached:
        if calculus.quiet(state):
            continue
        seen = [state]
        current = state
        budget = sum(trace.bound(recorded.capture.trace).values()) + 1
        for _ in range(budget):
            offered = calculus.enabled(current)
            if not offered:
                break
            current = calculus.apply_step(current, rng.choice(offered))
            assert all(current != before for before in seen), "the walk revisited a state"
            seen.append(current)
        assert calculus.quiet(current), "the walk did not reach a quiescent state within the budget"
        walked += 1
    assert walked, "every captured state was already quiet, so the walk tested nothing"


@pytest.mark.parametrize("seed", SEEDS)
async def test_termination(seed: int) -> None:
    """**Theorem 73(2)**: every maximal lifecycle sequence quiesces within `(K+3)(V(n)+1)` steps
    per fiber.

    `trace.bound` is that budget computed from the captured history, and the test is that each
    fiber's own lifecycle steps fit inside its own entry - so a non-terminating run fails here
    rather than hanging. The orchestration steps are left out of the count: the theorem assumes
    every step applies a lifecycle rule, so they are outside its hypotheses.
    """
    recorded = await _recorded(seed, retire=_all)
    budget = trace.bound(recorded.capture.trace)
    assert budget, "the captured history holds no fiber"
    for uid, allowed in sorted(budget.items()):
        spent = len(_lifecycle_steps(recorded.capture, uid))
        assert spent <= allowed, f"fiber {uid} took {spent} lifecycle steps against a budget of {allowed}"
    assert calculus.quiet(trace.states(recorded.capture.trace)[-1])


@dataclass(slots=True)
class Growth:
    """The config of the unbounded self-instantiating component: a switch and a count."""

    ledger: Ledger
    grow: bool = True


def _unbounded() -> Component[Growth]:
    """A component each of whose fibers instantiates one more of the same (Definition 52).

    Built in a closure rather than at module scope so the self-reference is a local cell and
    this module mutates no global state. `grow` is the cleanup switch, not part of the claim:
    every assertion below is taken while it is still set.
    """
    cell: list[Component[Growth]] = []

    async def spawns_a_copy(ctx: Any, config: Growth) -> AsyncIterator[Inverse | None]:
        config.ledger.acquire("spawns_a_copy")
        if config.grow:
            ctx.use(cell[0], config)

        def release() -> None:
            config.ledger.release("spawns_a_copy")

        yield release

    made = _written(spawns_a_copy, name="spawns_a_copy")
    cell.append(made)
    return made


async def test_assumption_is_load_bearing(runtime: Runtime) -> None:
    """**Theorem 73(2), negative**: the hypotheses are load-bearing.

    The theorem assumes `len(e_n) ≤ K` for every `n` **and** that the set `N` of names is finite
    (paper line 2543). An unbounded self-instantiating component denies the second: every fiber
    instantiates one more, so the registry grows for as long as the loop runs and no budget
    stated over a finite `N` bounds the run. "Does not quiesce" in the only form a bounded test
    can state it is therefore that the registry is **still growing** at the last reading, every
    reading past the budget that bounds one fiber: a quiescent state is one no step leaves, and
    this run leaves every state it reaches.

    `trace.bound`'s own budget for one such fiber is `(K+3)(V+1)` with `K = 1` and `V = 1`,
    which is 8, so a run that has passed that many *fibers* - each with steps of its own still
    to take - is one no per-fiber bound describes.

    **A point reading of `quiet()` is not the right check and is deliberately not made.** A
    `ctx.use` returns before its own O-Insert (Algorithm 1 Line 18: the handle comes back before
    the first step), so between one generation's L-Finish and the next generation's entry every
    row really is settled and `quiet` - a predicate on rows (eq. 49) - answers True. Those
    moments are transient, and growth is what distinguishes them from quiescence.
    """
    ledger = Ledger()
    config = Growth(ledger=ledger)
    runtime.root.use(_unbounded(), config)
    readings: list[int] = []
    async with asyncio.timeout(PATIENCE):
        for _ in range(6):
            for _ in range(8):
                await asyncio.sleep(0)
            readings.append(len(tuple(runtime.rows())))
    assert readings == sorted(readings), f"the registry shrank: {readings}"
    assert readings[-1] > readings[0], f"the registry did not grow: {readings}"
    assert readings[-1] > 8, f"the run stayed inside a single fiber's own budget: {readings}"
    assert ledger.acquired["spawns_a_copy"] >= readings[-1] - 1
    # Cleanup, outside the claim: the switch is what lets the composition quiesce at all.
    config.grow = False
    await _quiesce(runtime)
    assert Inspection(runtime).quiet()


# --- Lemmas 78 and 79: transposition and deletion --------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
async def test_transposition(seed: int) -> None:
    """**Lemma 78** (transposition): two adjacent steps at distinct fibers that both apply an
    activation rule - or an activation rule followed by an orchestration rule - can be
    exchanged, and the two orders reach the same `γ^{t+2}`.

    Through `trace.transpose`, which refuses with the clause that blocks it, so a refusal is a
    reading of the lemma's hypotheses rather than a failure. The endpoint is compared at `≃`,
    which is what Lemma 78 and Theorem 80(2) are stated at.
    """
    recorded = await _recorded(seed, retire=_some)
    original = recorded.capture.trace
    end = trace.states(original)[-1]
    swapped = 0
    refused = 0
    for index in range(len(original.steps) - 1):
        moved = trace.transpose(original, index)
        if isinstance(moved, Violation):
            refused += 1
            assert moved.claim and moved.citation and moved.detail
            continue
        assert calculus.state_equiv(trace.states(moved)[-1], end, EQ), (
            f"transposing steps {index} and {index + 1} moved the endpoint"
        )
        swapped += 1
    assert swapped, "no adjacent pair of the captured history is transposable"
    assert refused, "every adjacent pair transposed, so the lemma's hypotheses are untested"


@pytest.mark.parametrize("seed", SEEDS)
async def test_episode_deletion(seed: int) -> None:
    """**Lemma 79** (deletion): deleting a closed episode preserves the final store up to `≃_K`.

    Read over the **`CONFLUENT`** shapes, as the lemma's totality hypothesis requires, and at an
    episode whose closing meets its other two: `provide_counter`'s, because no component of
    `RECORDING` declares `COUNTER`, so there is no `m` with `n ≺ m` whose episode could close,
    and because it instantiates nothing, so the set `R` of drawn names is empty. Retiring any
    provider something depends on would close a dependent's episode too and put the comparison
    outside the lemma.

    `≃` outside `R` is asserted as well - the lemma's own second conclusion - which with `R`
    empty is `≃` everywhere.
    """
    recorded = await _recorded(seed, retire=_only("provide_counter"))
    uid = recorded.capture.names["provide_counter"]
    episodes = _closed(recorded.capture, uid)
    assert len(episodes) == 1, f"expected one closed episode of provide_counter, found {episodes}"
    before = trace.states(recorded.capture.trace)[-1]
    assert calculus.quiet(before), "Lemma 79 is stated at a sequence reaching a quiescent state"
    shorter = trace.delete_episode(recorded.capture.trace, episodes[0])
    after = trace.states(shorter)[-1]
    assert calculus.store_equiv(after, before, EQ), (
        f"deleting the episode moved the final store: {_values(after)} against {_values(before)}"
    )
    assert calculus.state_equiv(after, before, EQ)
    assert len(shorter.steps) < len(recorded.capture.trace.steps), "nothing was deleted"
    with pytest.raises(Violation, match="Lemma 79"):
        trace.delete_episode(recorded.capture.trace, Episode(uid=uid, begin=0, end=None))


# --- Definition 76, Lemma 77: support at quiescence -------------------------------------------


async def test_support_equals_active(runtime: Runtime, confluent: tuple[Component[Any], ...]) -> None:
    """**Lemma 77** (support at quiescence): with `≺` acyclic, at a quiescent state, and with
    every component total on its provision, the support set is exactly the ACTIVE set.

    Over `CONFLUENT`, which is the partition the hypothesis holds of. `calculus.support` is
    Definition 74's recursion over `(τ, π, d, p)` alone - no lifecycle state is read on the way
    in - so the two sets agreeing is a real claim about the run and not a restatement of it.
    """
    from libs.cordis.tests import cordis_catalogue

    ledger = Ledger()
    for entry in confluent:
        runtime.root.use(entry, cordis_catalogue.ToyConfig(name=entry.name, ledger=ledger))
    await _quiesce(runtime)
    state = _projected(runtime)
    assert calculus.quiet(state)
    assert calculus.acyclic(calculus.precedence(confluent)) is None, "CONFLUENT's `≺` holds a cycle"
    assert calculus.support(state) == calculus.active_set(state), (
        f"support {sorted(calculus.support(state))} against active {sorted(calculus.active_set(state))}"
    )
    assert len(calculus.active_set(state)) == len(tuple(runtime.rows())) > len(confluent)


async def test_partial_provision_breaks_it(runtime: Runtime, partial: tuple[Component[Any], ...]) -> None:
    """**Lemma 77, negative**: drop Definition 76's totality and the support set strictly
    exceeds the ACTIVE set.

    Over `PARTIAL`, with the conditionally-provisioning component configured not to provide.
    Definition 74 reads `p` - the keys a component *may* provide - not `dom(σ)`, so its
    dependent is **supported** and never becomes ACTIVE: that gap is exactly what totality
    closes, and the fixture carries the dependent for this reason (`cordis_catalogue`'s
    `_consume_log`).
    """
    from libs.cordis.tests import cordis_catalogue

    ledger = Ledger()
    for entry in partial:
        runtime.root.use(
            entry,
            cordis_catalogue.ToyConfig(
                name=entry.name, ledger=ledger, flag=entry.name != "maybe_provide_log"
            ),
        )
    await _quiesce(runtime)
    state = _projected(runtime)
    assert calculus.quiet(state)
    assert calculus.active_set(state) < calculus.support(state), (
        "the support set does not exceed the ACTIVE set, so the partial provision was provided"
    )
    withheld = calculus.support(state) - calculus.active_set(state)
    assert {fiber.name for fiber in runtime.rows() if fiber.uid in withheld} == {"consume_log"}, (
        f"the gap is at {sorted(withheld)}"
    )
    assert LOG not in {impl.key for impl in runtime.store.values()}


# --- Theorem 80: confluence -------------------------------------------------------------------


async def _loaded(
    components: tuple[Component[Any], ...], /, *, turns: int, flags: Mapping[str, bool] = frozendict()
) -> tuple[Runtime, Ledger]:
    """One run of a catalogue partition at one interleaving.

    The **inputs** are the same at every call - one `use` per component, in the partition's own
    order - and `turns` varies only how many event-loop turns fall between them, which is the
    interleaving Theorem 80 quantifies over. A fresh `Ledger` per run, because two components of
    the partition install the ledger's own live count and a shared ledger would make the second
    run's values differ for a reason that is not the theorem.
    """
    from libs.cordis.tests import cordis_catalogue

    runtime = Runtime()
    ledger = Ledger()
    async with asyncio.timeout(PATIENCE):
        for entry in components:
            runtime.root.use(
                entry,
                cordis_catalogue.ToyConfig(name=entry.name, ledger=ledger, flag=flags.get(entry.name, True)),
            )
            for _ in range(turns):
                await asyncio.sleep(0)
    await _quiesce(runtime)
    return runtime, ledger


def _by_name(runtime: Runtime, /) -> dict[str, Uid]:
    """The uid each component's fiber was drawn at, which is what a bijection is built from."""
    found: dict[str, Uid] = {}
    for fiber in runtime.rows():
        assert fiber.name not in found, f"two fibers named {fiber.name!r}: no bijection is determined"
        found[fiber.name] = fiber.uid
    return found


async def test_confluence(confluent: tuple[Component[Any], ...]) -> None:
    """**Theorem 80** (confluence): the same orchestration inputs under any interleaving reach
    `≃_K`-equal stores, up to a renaming of the names the run drew.

    Over **`CONFLUENT`**, because "confluence excludes failed fibers, and has to: whether an
    iteration raises depends on the state it meets, so one schedule may fail a fiber where
    another completes it" (paper lines 2915-2917).

    Two readings, both asserted. `≃_K` needs no renaming at all - it compares the bindings, and
    a binding is named by its key - so the stores are compared directly. `≃` does: it compares
    the registry domain and the committed views, which are maps of *names*, so the bijection
    `calculus.rename` applies is what Theorem 80(2) means by "up to a uid renaming".
    """
    first, _ = await _loaded(confluent, turns=0)
    second, _ = await _loaded(confluent, turns=3)
    here = _projected(first)
    there = _projected(second)
    assert calculus.quiet(here) and calculus.quiet(there)
    assert calculus.store_equiv(here, there, EQ), f"{_values(here)} against {_values(there)}"
    assert _values(here), "both runs reached an empty store, so this compares nothing"
    bijection = {uid: _by_name(second)[name] for name, uid in _by_name(first).items()}
    assert len({bijection.get(uid, uid) for uid in here.fibers}) == len(here.fibers)
    assert calculus.state_equiv(calculus.rename(here, bijection), there, EQ), (
        "the two interleavings disagree on a control field after the renaming"
    )


async def test_confluence_excludes_failed_fibers(failing: tuple[Component[Any], ...]) -> None:
    """**Theorem 80, scoped**: over `FAILING` the two interleavings agree on every **non-failed**
    fiber, and may differ only in a failed fiber's lifecycle state - "and by Corollary 69, in
    nothing else" (paper line 2917).

    The scoping is the strongest form the paper licenses over this partition, and the assertions
    are written so that the exclusion is visible: the failed set is identical in both runs and
    non-empty, and the comparison is taken over the states with those rows dropped. The ledger
    is read per component name, never globally - `_bad_inverse` leaks its acquire by
    construction, so a global `balanced()` would be false for a reason that is not the theorem.

    The failed set is the **iteration** failure alone, which is not an oversight: a load with
    nothing retired never runs an inverse, so `_bad_inverse`'s refusal to release is not reached
    here and that fiber comes up ACTIVE like any other. Its own failure route is a recovery
    failure, which §1.8 keeps outside the calculus and `..._lifecycle.py` asserts.
    """
    first, first_ledger = await _loaded(failing, turns=0)
    second, _ = await _loaded(failing, turns=3)
    failed = {
        name: tuple(sorted(fiber.name for fiber in runtime.rows() if _row(fiber).failed))
        for name, runtime in (("first", first), ("second", second))
    }
    assert failed["first"] == failed["second"] == ("raises_on_second_iteration",), failed
    survivors = {entry.name for entry in failing} - set(failed["first"])

    def without_failures(runtime: Runtime, /) -> State:
        state = _projected(runtime)
        kept = {fiber.uid for fiber in runtime.rows() if not _row(fiber).failed}
        return State(
            fibers=frozendict({uid: row for uid, row in state.fibers.items() if uid in kept}),
            next_uid=state.next_uid,
        )

    assert calculus.store_equiv(without_failures(first), without_failures(second), EQ)
    assert calculus.active_set(without_failures(first)) == frozenset(
        fiber.uid for fiber in first.rows() if not _row(fiber).failed
    )
    for name in survivors:
        assert first_ledger.live(name) == 1, f"{name} did not install exactly once"
    assert first_ledger.live("bad_inverse") == 1, (
        "`_bad_inverse` released after all, so this partition no longer carries the leak its "
        "docstring promises and a global `balanced()` would be the right assertion"
    )


async def test_quiescent_equals_static_load(confluent: tuple[Component[Any], ...]) -> None:
    """**§4.3.5's headline**: a run that quiesces is `≃_K` the from-scratch static load of the
    components that ended ACTIVE.

    The first run loads everything and then retires two leaves; the second loads, from scratch,
    exactly the components the first left ACTIVE. That the two stores agree at `≃_K` is the
    claim incremental reconciliation rests on - what a composition *is* does not depend on the
    path it took to get there.
    """
    from libs.cordis.tests import cordis_catalogue

    runtime = Runtime()
    ledger = Ledger()
    issued = {
        entry.name: _row(runtime.root.use(entry, cordis_catalogue.ToyConfig(name=entry.name, ledger=ledger)))
        for entry in confluent
    }
    await _quiesce(runtime)
    for name in ("diamond_sink", "provide_ids"):
        issued[name].retire()
    await _quiesce(runtime)
    survived = {fiber.name for fiber in runtime.rows() if fiber.state is FiberState.ACTIVE}
    assert survived and survived < {fiber.name for fiber in runtime.rows()}

    fresh, _ = await _loaded(tuple(entry for entry in confluent if entry.name in survived), turns=1)
    assert calculus.store_equiv(_projected(runtime), _projected(fresh), EQ), (
        f"{_values(_projected(runtime))} against {_values(_projected(fresh))}"
    )
    assert {fiber.name for fiber in fresh.rows() if fiber.state is FiberState.ACTIVE} == survived


def _stepping(
    value: str, /, *, inject: tuple[Key[Any, Any], ...] = (), provide: Key[Any, Any] | None = None, name: str
) -> Component[Ledger]:
    """A component of two iterations with a suspension between them, so that a retirement can
    reach it, or its provider, while it is `LOADING`. It acquires once, reads what it declares,
    and installs what it read into what it provides, so a load against the wrong resolution
    reads differently at the endpoint."""

    async def apply(ctx: Any, ledger: Ledger) -> AsyncIterator[Inverse | None]:
        ledger.acquire(name)
        yield lambda: ledger.release(name)
        read = tuple(ctx[key] for key in inject)
        await asyncio.sleep(0)
        if provide is not None:
            ctx.set(provide, "/".join((value, *read)))
        yield None

    return _written(apply, inject=inject, provide=() if provide is None else (provide,), name=name)


_FIRST_DB = _stepping("db1", provide=DB, name="first_db")
_SECOND_DB = _stepping("db2", provide=DB, name="second_db")
_ORCHESTRATED: tuple[Component[Ledger], ...] = (
    _FIRST_DB,
    _stepping("cache", inject=(DB,), provide=CACHE, name="cache"),
    _stepping("sink", inject=(CACHE,), name="sink"),
    _stepping("port", provide=PORT, name="port"),
    _stepping("leaf", inject=(DB,), name="leaf"),
)


async def _orchestrated(turns: Callable[[], Awaitable[None]], /) -> tuple[State, dict[str, Any], Ledger]:
    """One schedule of **one** orchestration: the load, the provider's retirement and removal,
    a replacement provider, and the retirement of a consumer. `turns` is what happens between
    two orchestration steps, which is all a schedule may choose; the removal waits for its
    premises, as O-Remove must."""
    runtime = Runtime()
    ledger = Ledger()
    issued: dict[str, Fiber] = {}
    async with asyncio.timeout(PATIENCE):
        for entry in _ORCHESTRATED:
            issued[entry.name] = _row(runtime.root.use(entry, ledger))
            await turns()
        issued["first_db"].retire()
        await turns()
        await issued["first_db"]
        runtime.remove(issued["first_db"])
        await turns()
        issued["second_db"] = _row(runtime.root.use(_SECOND_DB, ledger))
        await turns()
        issued["leaf"].retire()
        await turns()
    await _quiesce(runtime)
    state = _projected(runtime)
    named = {fiber.uid: fiber.name for fiber in runtime.rows()}
    reading: dict[str, object] = {
        fiber.name: (
            fiber.state,
            fiber.retired,
            sorted(named[impl.fiber.uid] for impl in (_row(fiber).committed or {}).values()),
        )
        for fiber in runtime.rows()
    }
    reading["store"] = _values(state)
    return state, reading, ledger


async def test_confluence_over_retirement_and_replacement() -> None:
    """**Theorem 80** (confluence) where scheduling can matter: the same orchestration steps,
    with a provider retired and replaced and a consumer retired, under schedules that put each
    of them while fibers are mid-load, mid-unload or settled, reach one state (Lemma 79's closed
    episodes leave no trace)."""

    def turning(rng: random.Random, /) -> Callable[[], Awaitable[None]]:
        async def turns() -> None:
            for _ in range(rng.choice((0, 0, 1, 2, 3, 5))):
                await asyncio.sleep(0)

        return turns

    async def settled() -> None:
        for _ in range(40):
            await asyncio.sleep(0)

    state, expected, ledger = await _orchestrated(settled)
    assert calculus.quiet(state)
    assert expected["store"] == {"db": "db2", "cache": "cache/db2", "port": "port"}
    assert expected["sink"][0] is FiberState.ACTIVE and expected["leaf"][0] is FiberState.INACTIVE

    for seed in range(60):
        state, reading, ledger = await _orchestrated(turning(random.Random(seed)))
        assert calculus.quiet(state)
        assert reading == expected, f"schedule {seed} reached a different state"
        held = {
            name: ledger.live(name) for name in ("first_db", "leaf", "second_db", "cache", "sink", "port")
        }
        assert held == {"first_db": 0, "leaf": 0, "second_db": 1, "cache": 1, "sink": 1, "port": 1}, (
            f"schedule {seed} left something acquired that no surviving fiber holds"
        )


# --- conformance ------------------------------------------------------------------------------

SHAPES: tuple[tuple[str, Mapping[str, Any]], ...] = (
    ("partial-retirement", {"retire": _some, "during": ("two_stage",)}),
    ("every-fiber-retired", {"retire": _all}),
    ("retired-and-removed", {"retire": _all, "remove": True, "during": ("two_stage",)}),
)
"""The input shapes the conformance comparison is read over - **the ones the other history
tests use**, by name.

Conformance is what licenses §4.2 step 6 at all: every property above is stated over sequences
of *rules*, and a captured history is one such sequence only insofar as this test establishes
it. So a shape that no conformance run covers is a shape whose captures are held to per-step
admissibility and nothing else, and a projector defect that appears only under full retirement
or after an O-Remove pass would cost those tests their meaning silently. `retire=_some` with a
mid-load retirement is `test_preservation`'s and `test_no_deadlock`'s, `retire=_all` is
`test_recovery_exactness`'s, `test_termination`'s, `test_terminal_recovery_empties_the_table`'s
and `test_ordering_brackets_every_episode`'s, and the removing shape is
`test_per_step_invariants`'."""


@pytest.mark.parametrize("shape", [pytest.param(inputs, id=name) for name, inputs in SHAPES])
@pytest.mark.parametrize("seed", SEEDS)
async def test_shell_conforms_to_the_calculus(seed: int, shape: Mapping[str, Any]) -> None:
    """**Conformance**: the shell's observable trace is an admissible `calculus` history, and it
    quiesces where `calculus` does.

    Admissibility is `trace.states`, which refuses a sequence whose every step is not applicable
    at the state it is taken at; the capture is held to the live run at **two** points, so a
    projection that dropped a stage fails here rather than passing vacuously.

    The two points are not interchangeable, and which one carries which claim is the thing to
    know before changing either. The **load** - the journal's prefix, projected against the tags
    that held at the first quiescent point - is where the *store* comparison bites: every
    component is ACTIVE there and the store holds a binding per provider, so a moved value is
    caught (verified by moving one). The **endpoint** carries the lifecycle tags, the outcomes
    and `quiet`; its store comparison is `{} == {}` for a seed whose retirements took every
    provider, which is why the load is compared as well rather than only this.

    It runs over every input shape in `SHAPES`, which are the shapes the other history tests
    use, because conformance is what licenses reading those tests' captures as rule sequences at
    all - a shape no conformance run covers is one whose captures are held to per-step
    admissibility and nothing else. The endpoint store comparison is therefore `{} == {}` on the
    fully-retiring shapes by construction, and `_values(end) or recorded.retired` is what keeps
    an *empty* endpoint with nothing retired from passing.

    Four further things this test fixes rather than leaves to a reader:

    - the comparison is restricted to **iteration** failures (§1.8's `Row.outcome` row): the
      calculus models `L-Divert-Fail` and nothing else, so a `RecoveryFailed` - a host concern
      with no rule behind it - is outside what conformance checks, which is why `RECORDING_
      FAILING` carries a raising iteration and no bad inverse;
    - the steps the projector supplied itself are **only** the three unobservable tag writes,
      asserted by rule *and* by write inventory - no supplied repair wrote a table - so a repair
      cannot have invented a provision or an instantiation;
    - the one rule whose presence is claimed of the **shell** rather than of the history,
      `L-Divert`, is read over the observed steps alone: the aborting L-Divert is also what a
      repair takes, so reading it over every step would be satisfied by the projector;
    - **`Loader.patch_isolation` is exempt** (§2.7(2)) and the exemption is named here, so
      removing it is a visible change. Nothing this test drives reaches that path: a realm
      reassignment rewrites `d_n`/`p_n` on a live fiber, which Lemma 59(5) forbids outright, and
      `..._loader.py::test_patch_isolation_equals_revision` holds it to its endpoint instead.
    """
    recorded = await _recorded(seed, components=RECORDING_FAILING, **shape)
    reached = trace.states(recorded.capture.trace)
    end = reached[-1]

    assert PATCH_ISOLATION_IS_EXEMPT == "Loader.patch_isolation"
    # That nothing here reaches the exempt path, read off the **store** rather than off the
    # journal: a journal holds only what a component reported and no recording component calls
    # `isolate`, so "no event mentions isolation" is true however the shell behaved. Every slot
    # standing at its key's own realm (Definition 24's diagonal) is the observable fact that no
    # realm was reassigned, and it is also the assumption `_projected` rests on.
    assert all(realm is impl.key.own_realm for realm, impl in recorded.runtime.store.items()), (
        "a store slot stands at a realm that is not its key's own, so something isolated and "
        "the Lemma 59 exemption this test names may be in play"
    )

    assert {step.rule for _, step in recorded.capture.inserted} <= {"L-Leave", "L-Divert", "L-Unload"}, (
        "the projector supplied a step that is not one of the three unobservable tag writes"
    )
    for index, step in recorded.capture.inserted:
        written = frozenset(cell.kind for cell in trace.writes(reached[index], reached[index + 1]))
        assert written <= trace.table1(step.rule), (
            f"the supplied {step.rule} at fiber {step.uid} wrote "
            f"{sorted(written - trace.table1(step.rule))}, which Table 1 does not give it"
        )
        if step.rule != "L-Unload":
            assert "table" not in written, (
                f"the supplied {step.rule} at fiber {step.uid} wrote a table, so a repair can "
                f"manufacture store content after all - only the aborting L-Divert and L-Leave "
                f"may be supplied as repairs, both of whose `Ψ^t` is `idΓ`"
            )

    loaded = _capture(
        Journal(events=list(recorded.journal.events[: recorded.midpoint])), _tags(recorded.loaded)
    )
    at_rest = trace.states(loaded.trace)[-1]
    assert _values(at_rest), "the loaded composition holds no binding, so this compares nothing"
    assert calculus.store_equiv(at_rest, recorded.loaded, EQ), (
        f"the capture of the load disagrees with the store it left: {_values(at_rest)} against "
        f"{_values(recorded.loaded)}"
    )
    assert _tags(at_rest) == _tags(recorded.loaded)
    # §4.2 step 4 asks for a check at **every** `settle()` point and not only the last, and the
    # load is the other one this run has: well-formed, and `quiet` where the shell settled.
    assert calculus.well_formed(at_rest) and calculus.well_formed(recorded.loaded)
    assert calculus.quiet(at_rest) and calculus.quiet(recorded.loaded), (
        "the shell settled at the load against a state the calculus does not call quiet"
    )
    assert calculus.enabled(recorded.loaded) == ()

    live = _projected(recorded.runtime)
    assert _values(end) or recorded.retired, (
        "the endpoint store is empty with nothing retired, so neither comparison reads a store"
    )
    assert calculus.store_equiv(end, live, EQ), (
        f"the captured history ends at a store the run does not hold: {_values(end)} against {_values(live)}"
    )
    assert {uid: row.state for uid, row in end.fibers.items()} == {
        uid: row.state for uid, row in live.fibers.items()
    }, "the captured history ends at lifecycle tags the run does not hold"
    assert {uid for uid, row in end.fibers.items() if row.outcome is not None} == {
        fiber.uid for fiber in recorded.runtime.rows() if _row(fiber).failed
    }, "the captured history disagrees with the run about which fibers failed"

    assert calculus.quiet(end), "the shell settled at a state the calculus does not call quiet"
    assert calculus.enabled(end) == (), "a quiescent shell state still offers a lifecycle rule"
    assert Inspection(recorded.runtime).quiet() == calculus.quiet(end)
    supplied = {index for index, _ in recorded.capture.inserted}
    observed = {step.rule for index, step in enumerate(recorded.capture.trace.steps) if index not in supplied}
    assert "L-Divert-Fail" in observed, "the run held no failure, so §4.4's route is unchecked"
    if shape.get("during"):
        # Read over the **observed** steps alone, not over the whole history: the aborting
        # L-Divert is also what a repair takes, so `"L-Divert" in {every rule the trace holds}`
        # would be satisfied by the projector's own step and would say nothing about the shell.
        assert "L-Divert" in observed, "the run held no mid-load diversion (see MID_LOAD_TURNS)"
