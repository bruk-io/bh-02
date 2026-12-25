"""The shared records and the three shell shapes (DESIGN.md §1.2b).

**R-E.** The one pure module every other module annotates against: the tables, the view
types, the lifecycle tag, and three `Protocol`s. It defines **no behaviour at all** — not one
function body — which is why it can sit beneath `coeffects` while naming the shell's shapes,
and it is what keeps §5.1's genuine call cycle (Algorithm 3 → 5 → 1 → component → 2 → 3) from
forcing one fat shell file: the cycle is through behaviour, not through types, so `fiber.py`,
`context.py` and `registry.py` are three files with no edge between two of them.

The protocols are **not** `@runtime_checkable`: they are static shapes, not checks. Their
attributes are plain mutable annotations rather than read-only properties, because Algorithm 5
writes `state`, `target`, `committed`, `inertia` and `outcome` from `registry.py`.

Two names sit here rather than where §1 lists them, because this module may not import the
module that lists them and both are fields of its own records:

- `Origin` (§1.7 lists it under `decisions`) is `FiberLike.origin`'s type, and
  `model` has no `decisions` row. `decisions` imports it from here, so
  `cordis.decisions.Origin` still resolves.
- `Dispose` (§1.9 lists it under `engine`) is `ContextLike.effect`'s return, and `model` has
  no `engine` row, so it is declared in `effects` beside the identical `Composite` and
  `engine` imports it from there.
"""

import asyncio
from collections.abc import Callable, Coroutine, Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import Any, Literal, Protocol

from cordis.effects import Accumulator, Callback, Dispose
from cordis.keys import Key, NoTarget, Realm, Uid

__all__ = [
    "Candidate",
    "ContextLike",
    "FiberLike",
    "FiberState",
    "HostLike",
    "Impl",
    "Instantiation",
    "Intercepts",
    "NotifyTest",
    "Origin",
    "Realms",
    "Store",
    "Target",
    "View",
]

type Store = frozendict[Realm, Impl[Any]]
"""`σ : (r : R) ⇀ 𝒱_r` — `ctx[@@store]` (Table 2).

**Keyed by realm alone**, per Definition 24 and paper line 1082's "two keys sharing a realm
sharing one binding": a `(key, realm)`-keyed store would give two keys isolated to one realm
two independent bindings, which is Definition 24's mechanism removed. §4.4's `K × R` pairing
is a pair-keyed *declaration* set in the calculus, never a pair-keyed store."""

type Realms = frozendict[Key[Any, Any], Realm]
"""`ρ : K ⇀ R` — `ctx[@@isolate]`. A key outside `dom(ρ)` resolves to its own realm
(Definition 24), which is `Key.own_realm`."""

type Intercepts = frozendict[Key[Any, Any], Any]
"""`ι : (k : K) → ℳ_k` — `ctx[@@intercept]`; absent means `ε_k`."""

type View = frozendict[Key[Any, Any], Impl[Any]]
"""`ω` — `fiber.committed`, holding the same `Impl` objects the store holds (R-C)."""

type Target = frozendict[Key[Any, Any], Uid]
"""The uid projection of `ω`; `fiber.target` is `Target | NoTarget`.

Stored as the map itself, not a hash of it (OD-3): a hash admits collisions, and the point of
the comparison (paper line 3273) is that a replaced provider cannot be mistaken for the one it
replaced."""

type Origin = Literal["none", "iteration", "recovery"]
"""Where a carried outcome came from (§1.7).

§4.4's withholding clause is specific: "an **effect function** that raised is not retried
against an unchanged environment" (paper lines 2909-2910). A `RecoveryFailed` from an inverse
is a case the paper is silent on, and conflating the two would let one bad inverse permanently
withhold re-entry from a fiber whose environment is fine."""

type NotifyTest = Callable[[Candidate, Key[Any, Any]], bool]
"""Algorithm 3 Line 5's membership test, which Algorithm 7 Line 18 substitutes `affected` for.

It is a *required* argument of `decisions.candidates`, not a defaulted one: Line 5 compares
the candidate's realm for the key against the **notifying context's** realm, and nothing a
`NotifyTest` receives names that context, so a default built inside `candidates` could only
collapse to `key ∈ inject` and would drop the realm discipline lines 3292-3294 rely on."""


class FiberState(StrEnum):
    """`θ` (Definition 49 eq. 43) — **exactly four**, per R-G.

    LOADING is the paper's `Reloading` (Table 2). A failed fiber is INACTIVE with an
    `outcome`; `FAILED` is `inspection`'s derived label, not a member here — a fifth member
    parallel to INACTIVE would make a failed fiber unremovable (O-Remove's premise is
    `θ_n = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`), so the design's own stated exit for a failure could never run.
    """

    INACTIVE = auto()
    LOADING = auto()
    ACTIVE = auto()
    UNLOADING = auto()


@dataclass(frozen=True, slots=True)
class Impl[V]:
    """Table 2's `Impl` (paper line 3018) — **R-C**: one record per binding.

    Installed into the store slot and handed, *by reference*, into every dependent's
    `fiber.committed`, so `impl.fiber.uid` is what `decisions.target_view` tuples and what
    `relied` reads, and `impl.fiber.ctx` is what Algorithm 7 Line 7 dereferences for `δ_k`,
    with no registry round trip. `ctx` is the context the `set` was issued on, which may be a
    derived child of `fiber.ctx`.

    `install` is which `set` made the record: a new atom for each, and carried over by
    `dataclasses.replace`, so a binding an operation has lifted (eq. 31) or a splice has moved
    is still the install it was, and one withdrawn and installed afresh is not.
    """

    key: Key[V, Any]
    value: V
    fiber: FiberLike
    ctx: ContextLike
    install: object = field(default_factory=object, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class Candidate:
    """The projection Algorithm 3 Line 5 and Algorithm 7 Line 17 need of one registry row.

    Declared here because three modules take it: `decisions.candidates` consumes it,
    `registry` builds it, `composition.affected` returns a predicate over it.

    **`tags` is the RESOLVED delimiter table, read through the context's parent chain, not the
    tags a context wrote itself** (settled at wave 2; §1.2b). The paper leaves `registry` no
    choice: eq. 64 holds *because* "a delimiter is written on a context and inherited by every
    context derived from it" (paper lines 3436-3437), so `γ'[δ_k] = d₁ ⟺ γ'` is derived from
    the entry's context. Algorithm 7 Line 6 writes the fresh tag on the **entry's** context
    alone, and `affected` then asks every candidate whether it inherits that write. Project
    only locally-written tags and every descendant dependent that wrote no tag of its own —
    which is all of them — reads as not owning, `own` never separates anybody, and the whole
    mechanism of §5.2.1's reassignment is silently gone. `realms` likewise resolves through the
    parent chain, by §1.4's sharing rule rather than by eq. 64: what Line 17 reads off it is
    membership in `{s₁, s₂}`, which the paper takes from `fiber.ctx[@@isolate][k]` whether or
    not Line 8's write has landed yet.
    """

    uid: Uid
    inject: frozendict[Key[Any, Any], Any]
    realms: Realms
    tags: frozendict[Key[Any, Any], object]


@dataclass(frozen=True, slots=True)
class Instantiation:
    """Algorithm 4 Lines 7-9 as a value: Definition 48's interface plus the bound configuration.

    `apply_for` takes the *derived* context and returns `e`, because Line 9 binds `fiber.apply`
    against `fiber.ctx`, which does not exist until Line 8. Passing this instead of
    `(component, config)` is what lets `context.py` construct no `Fiber`.
    """

    inject: frozendict[Key[Any, Any], Any]
    provide: frozenset[Key[Any, Any]]
    name: str
    apply_for: Callable[[ContextLike], Callback]


class FiberLike(Protocol):
    """The readable and writable surface of Definition 49's tuple (all of it public in Table 2).

    `enrolment` is the one member beyond Definition 49 and Table 2 that is not Algorithm 5's
    own bookkeeping (§11): the dispose handle `Context.use` armed on the **parent's**
    accumulator for this row, i.e. the entry whose recovery is this row's O-Retire (Definition
    52). It is a field here rather than a registry-side table because `Context.use` holds the
    fiber only as a `FiberLike` and `Runtime.remove` receives one, so it is the smallest
    surface on which the one writer and the one reader meet. `None` before `use` arms the
    effect, and `None` again once `remove` has dropped the entry — which is also what breaks
    the fiber ↔ handle cycle, so the removed row is released by reference count and not only by
    the cyclic collector.
    """

    enrolment: Dispose | None
    uid: Uid
    inject: frozendict[Key[Any, Any], Any]
    provide: frozenset[Key[Any, Any]]
    name: str
    apply: Callback
    state: FiberState
    outcome: BaseException | None
    origin: Origin
    retired: bool
    committed: View | None
    target: Target | NoTarget
    inertia: asyncio.Task[None] | None
    dispose: Accumulator

    @property
    def ctx(self) -> ContextLike:
        """The derived realization (Definition 23), built once at instantiation."""
        ...

    @property
    def parent(self) -> ContextLike:
        """`π` — the context this fiber was instantiated on."""
        ...


class ContextLike(Protocol):
    """What a `Fiber`, an `Impl` and the runtime need of a context."""

    @property
    def fiber(self) -> FiberLike:
        """`ctx.fiber` (Algorithm 6 Line 2)."""
        ...

    @property
    def host(self) -> HostLike:
        """The runtime, as a protocol."""
        ...

    def __getitem__[V](self, key: Key[V, Any], /) -> V:
        """Algorithm 6: declared access, enforced against `d`."""
        ...

    def effect(self, callback: Callback, /, *, label: str | None = None) -> Dispose:
        """`effectΓ(e)` (Table 2) — the one primitive every other operation reduces to."""
        ...

    def tag(self, key: Key[Any, Any], /) -> object:
        """`ctx[δ_k]` — the delimiter Algorithm 7 Lines 7 and 17 read.

        A **named method** rather than a `__getitem__` slot, so a coeffect key can never
        reach an opaque slot: the `@@` notation is JS's answer to a collision Python does not
        have (paper lines 2985-2987).
        """
        ...

    def realms(self, keys: AbstractSet[Key[Any, Any]], /) -> Realms:
        """`ρ` **resolved through the parent chain**, restricted to `keys` (§1.4, §1.2b).

        The one reader of a context's resolved realm table, and the reason it is on the
        protocol rather than private to `Context`: `Candidate.realms` and `Claim.realms` are
        both *another* row's resolved table (§1.2b), and `registry.notify` builds Algorithm 3
        Line 5's test over the **notifying** context's. Both reach a context
        only as a `ContextLike`, and `under-exposed-access` forbids either reaching
        `Context._realms`, so without this member `registry` has no legal route to the table
        Algorithm 3 Line 5 compares against and `decisions.binding_test` has nothing to close
        over.

        A key absent from the result is a key the chain isolates nowhere:
        `coeffects.realm_of` then reads `key.own_realm`, Definition 24's diagonal, so a
        context that isolates nothing may answer `frozendict()`.
        """
        ...

    def derive_for(self, fiber: FiberLike, /) -> ContextLike:
        """Algorithm 4 Line 8's `ctx[fiber ↦ fiber]`."""
        ...


class HostLike(Protocol):
    """The runtime as its own shell halves see it."""

    def fresh_uid(self) -> Uid:
        """A uid drawn fresh and never reused (paper line 3274)."""
        ...

    @property
    def store(self) -> Store:
        """The one live store. Never held across an await: see the `commit` rule below."""
        ...

    def commit(self, store: Store, /) -> None:
        """Swap the whole store.

        **Every mutation of the store is a single await-free read-modify-write on the live
        `host.store`, and no caller may hold a store value across an await.** `Store` is an
        immutable `frozendict`, so a read-await-commit would silently drop any binding a
        concurrent provider installed in the window. The one place a store value is
        deliberately carried past an await is `fiber.committed`, which is a view, not the store.
        """
        ...

    def rows(self) -> Iterable[FiberLike]:
        """`dom(F_γ)`, unfiltered by lifecycle state (paper line 1747)."""
        ...

    def instantiate(self, on: ContextLike, spec: Instantiation, /) -> FiberLike:
        """Algorithm 4 Lines 7-9, and **nothing more**: construct, derive, bind.

        **It registers no row.** Line 7 builds a `Fiber`; putting it in `F_γ` is O-Insert's
        conclusion, which Definition 52 says the primitive *takes* — so registration is
        `insert`'s, called from inside `use`'s effect callback once the premise has been
        re-checked (§2.4). `Context.use` delegates here and constructs no `Fiber` (R-E).
        """
        ...

    def insert(self, fiber: FiberLike, /) -> None:
        """**O-Insert**: put the row in `F_γ`, after its premise has been re-checked.

        Separate from `instantiate` so §2.4's recommended spelling — "re-check *then* insert" —
        can be written at all. Registering inside `instantiate` made `use` insert eagerly and
        re-check afterwards against the registry its own row was already in, which needed a
        self-filter and left a `use` whose callback never ran (a disarmed parent effect, a
        refused re-check) holding an **INACTIVE, un-retired, never-refreshed** row whose
        provision claim stands against `plan_insert`/`relied`/`quiet` and which `remove`
        cannot drop, because O-Remove's `τ_n = ⊤` premise can never come to hold for it.
        """
        ...

    def remove(self, fiber: FiberLike, /) -> None:
        """**O-Remove**: drop the row and clear its uid.

        Without it a retired INACTIVE fiber keeps its provision claim forever, which Lemma
        62(2) excepts explicitly, and `Loader.revise`, HMR's entry swap and
        `patch_isolation`'s reference path would all raise `ProvisionConflict`.
        """
        ...

    def notify(
        self,
        ctx: ContextLike,
        keys: AbstractSet[Key[Any, Any]],
        test: NotifyTest | None = None,
        /,
    ) -> frozenset[FiberLike]:
        """Algorithm 3. Returns the fibers it refreshed so a caller can wait for them."""
        ...

    def refresh(self, fiber: FiberLike, /) -> None:
        """Algorithm 5 Lines 1-11."""
        ...

    def divert(self, fiber: FiberLike, target: Target | NoTarget, /) -> None:
        """Algorithm 5 Lines 4-11's inertia check, the one shared realization.

        Both `refresh` and Algorithm 4's retire closure go through it.
        """
        ...

    def spawn[T](
        self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False, eager: bool = False
    ) -> asyncio.Task[T]:
        """The one task factory, generic in the coroutine's result.

        `engine.arm` spawns `execute`, whose result is not `None`. `undoing=True` tags a
        disposal task, which `shutdown` leaves alone. `eager=True` runs the coroutine, inside
        this call, up to its first suspension, which is how an effect is applied where it is
        armed (Theorem 16); otherwise nothing of it runs before this returns.
        """
        ...

    def spawn_transition(self, coro: Coroutine[Any, Any, None], /) -> asyncio.Task[None]:
        """`spawn` plus the quiescence accounting, and the only entry point `divert` uses."""
        ...
