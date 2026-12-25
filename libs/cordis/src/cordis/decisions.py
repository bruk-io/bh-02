"""The per-step pure decisions (DESIGN.md §1.7; Definitions 49/53/54, Algorithms 3/5/6).

`decisions` never touches a task, the store object, a module or a file. Every function takes
values and returns a decision, and every one of them has an imperative half in `registry.py`
that acts on it. `Origin` is declared in `model` (its `FiberLike.origin` field needs it and
`model` has no `decisions` row) and re-exported here, which is where §1.7 lists it.

**`ρ` is read through `coeffects.realm_of` and nowhere else.** Definition 24's diagonal is one
object per `Key` (`Key.own_realm`, §1.2), so a second local reading of "the realm a key
resolves to" would be a second definition to keep in step. `target_view`, `resolve`,
`plan_insert` and `realm_test` all go through that one function.

**Two places the design is silent, decided here.**

1. `plan_insert` returns a `ProvisionConflict` naming the holder by **uid** and the claimant as
   `None`: `Claim` carries a uid rather than a fiber, and the premise is checked *before* the
   claimant is instantiated (§2.4), so nothing in scope names it. The renderer degrades
   gracefully (`fiber 7`, `fiber None`), and the shell — `Context.use`, which holds both the
   parent and, at the re-check, the fresh fiber — is where a message naming both can be built.
   This follows the precedent `coeffects.plan_set` set for `UndeclaredProvision`'s missing
   fiber, and the wave-3 integration settled it that way in §1.10a and §2.4: `use` re-raises
   with the holder resolved through `ctx.registry` and itself as the claimant.
2. `resolve_access` raises `UndeclaredAccess` when the frame chain runs out without a root
   frame. Algorithm 6's `repeat` terminates at Line 6, so the printed algorithm cannot reach
   that case; a pure function over an `Iterable[Frame]` can be handed any chain, and
   "exhausted the chain without finding a declaration" is the same answer Line 6 gives.
   Returning a sentinel instead is ruled out by paper line 3330.
"""

from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, Literal, cast

from cordis.coeffects import realm_of
from cordis.errors import InactiveAccess, ProvisionConflict, UndeclaredAccess
from cordis.keys import Key, NoTarget, Realm, Uid
from cordis.model import (
    Candidate,
    FiberState,
    Impl,
    NotifyTest,
    Origin,
    Realms,
    Store,
    Target,
    View,
)

__all__ = [
    "BindingTest",
    "Claim",
    "Frame",
    "Origin",
    "Quiescence",
    "Refresh",
    "Reliance",
    "ReloadExit",
    "UnloadExit",
    "binding_test",
    "candidates",
    "decide_refresh",
    "decide_reload_exit",
    "decide_unload_exit",
    "digest",
    "plan_insert",
    "provided",
    "quiet",
    "readers",
    "realm_test",
    "relied",
    "relied_coarse",
    "resolve",
    "resolve_access",
    "target_view",
]

Refresh = Literal["none", "record", "load", "unload"]
"""Algorithm 5 Lines 2-11's four outcomes."""

ReloadExit = Literal["active", "chain_unload"]
"""Algorithm 5 Lines 17-23's two outcomes."""

UnloadExit = Literal["inactive", "chain_reload"]
"""Algorithm 5 Lines 29-34's two outcomes."""


@dataclass(frozen=True, slots=True)
class Quiescence:
    """The projection `quiet` needs of one fiber.

    The field is **`has_outcome`, deliberately not `failed`**: it is `outcome is not None` —
    **any** outcome, an iteration raise and a recovery failure alike — because §4.4's clause
    is that a settled fiber carrying an error is quiet, and a recovery-failed fiber at a
    settled state is every bit as quiet as an iteration-failed one. `decide_refresh`'s
    `failed` parameter is a *different* predicate (`origin == "iteration"`), and two fields
    both spelled `failed` with two meanings is exactly the conflation this name avoids.
    """

    uid: Uid
    state: FiberState
    has_outcome: bool
    target: Target | NoTarget
    committed: Target | NoTarget


@dataclass(frozen=True, slots=True)
class Reliance:
    """The projection both readings of Definition 54 need of one row.

    `committed` is what `relied` reads (eq. 50, per-binding); `inject` and `realms` are what
    paper line 1902's coarser reading reads (per-fiber, at `(k, r)` pairs). One projection,
    two functions, so the asserted equality compares two computations over the same data.
    """

    uid: Uid
    installed: bool
    committed: View | None
    inject: frozenset[Key[Any, Any]]
    realms: Realms


@dataclass(frozen=True, slots=True)
class Claim:
    """The projection `plan_insert` needs of one registry row.

    Quantifies over `dom(F_γ)` **unconditionally on lifecycle state** (paper line 1747).
    """

    uid: Uid
    provide: frozenset[Key[Any, Any]]
    realms: Realms


@dataclass(frozen=True, slots=True)
class Frame:
    """One step of Algorithm 6's walk.

    `same_realm` says the frame's fiber resolves the accessed key to the realm the accessing
    context does (Definition 24); the accessor's own frame always says so.
    """

    uid: Uid
    committed: View | None
    inject: frozendict[Key[Any, Any], Any]
    is_root: bool
    same_realm: bool = True


def _provider(
    store: Store, realms: Realms, key: Key[Any, Any], active: AbstractSet[Uid], /
) -> Impl[Any] | None:
    """`provider_k(γ)`: the `Impl` at `ρ(k)` while its installing fiber is ACTIVE, else `None`.

    The one reading `target_view` and `resolve` share, which is what makes
    `digest(resolve(...)) == target_view(retired=False, ...)` and `resolve(...) is None ⟺
    target_view(...) is NoTarget` hold by construction rather than by two matching
    implementations — the agreement Algorithm 5 Lines 13-14 rests on (§2.5).

    It reads the slot at the realm and **does not check `impl.key == key`**: the store is keyed
    by realm alone, and two keys sharing a realm sharing one binding is Definition 24's whole
    mechanism (paper line 1082). The ACTIVE filter is eq. 46's: `σ_γ` is the union over ACTIVE
    fibers alone, so a binding a LOADING or UNLOADING fiber still holds in the store resolves
    no declaration (paper lines 3162-3163, 1904-1907).
    """
    impl = store.get(realm_of(realms, key))
    if impl is None or impl.fiber.uid not in active:
        return None
    return impl


def digest(view: View, /) -> Target:
    """The uid projection of `ω` — `{k: impl.fiber.uid}`.

    `target == fiber.target` is then the single comparison paper line 3273 asks for, and the
    **uid**-only projection is what makes lines 3273-3275 (a replaced provider never compares
    equal) and lines 3277-3279 (a self-overwrite is not observed) true together (R-C).
    """
    return frozendict({key: impl.fiber.uid for key, impl in view.items()})


def target_view(
    *,
    retired: bool,
    inject: AbstractSet[Key[Any, Any]],
    realms: Realms,
    store: Store,
    active: AbstractSet[Uid],
) -> Target | NoTarget:
    """**Definition 53 / eq. 48.**

    `NoTarget` when `τ_n`, or when some declared key has no **ACTIVE** provider (`σ_γ` is the
    union over ACTIVE fibers alone, eq. 46 — which is why `active` is a parameter and not read
    off the store).

    **It takes no `failed` flag** (R-H): Algorithm 5 Line 4's write is unconditional once Line
    3's guard passes, and §4.4's "`quiet` admits a failed fiber whatever its target view"
    (paper line 2911) only has content if a failed fiber's target is still recomputed.
    Withholding re-entry is Line 5's business, not Line 2's.

    The returned map is `frozendict()` for an empty `inject` — a real, falsy target and never
    `NoTarget` (R-D).
    """
    if retired:
        return NoTarget
    found: dict[Key[Any, Any], Uid] = {}
    for key in inject:
        impl = _provider(store, realms, key, active)
        if impl is None:
            return NoTarget
        found[key] = impl.fiber.uid
    return frozendict(found)


def resolve(
    *,
    inject: frozendict[Key[Any, Any], Any],
    realms: Realms,
    store: Store,
    active: AbstractSet[Uid],
) -> View | None:
    """Algorithm 5's `resolve(inject)` helper (paper line 3215).

    Returns the **same `Impl` objects** the store holds, by reference (R-C); `None` when some
    key is unresolved. **Synchronous**, which is what lets Algorithm 5 Lines 13-14 sit in one
    block with no await.

    An empty `inject` resolves to `frozendict()`, never `None`: the degenerate component is
    satisfied, not unresolved (R-D again, on the resolution side).
    """
    found: dict[Key[Any, Any], Impl[Any]] = {}
    for key in inject:
        impl = _provider(store, realms, key, active)
        if impl is None:
            return None
        found[key] = impl
    return frozendict(found)


def _row_is_quiet(row: Quiescence, /) -> bool:
    """eq. 49's three clauses for one fiber, with §4.4's amendment on the first.

    INACTIVE wants a ⊥ target, ACTIVE wants `target = ω`, and anything else — LOADING or
    UNLOADING, a transition in progress — is not quiet at all ("no transition left in
    progress", paper line 1810; eq. 49's third line is the proposition `⊥`).

    **The outcome clause relaxes the INACTIVE line and only that line.** It is the INACTIVE
    line a failed fiber violates: `decide_refresh` answers `"record"` for it for ever (R-G),
    so an iteration-failed fiber sits at a settled state holding a recomputed, possibly
    non-⊥ target (R-H) and without the amendment `quiet` would be false for all time —
    which is what "`quiet` admits a failed fiber whatever its target view" (paper line 2911)
    closes. Extending it to LOADING/UNLOADING would make `quiet` call a fiber mid-transition
    settled and so make it disagree with `settle()`'s transition count, which §1.10c requires
    to agree by construction.
    """
    match row.state:
        case FiberState.INACTIVE:
            return row.has_outcome or row.target is NoTarget
        case FiberState.ACTIVE:
            return row.target == row.committed
        case _:
            return False


def quiet(rows: Iterable[Quiescence], /) -> bool:
    """eq. 49, with §4.4's amendment: a failed fiber is quiet whatever its target view.

    The extra clause keys on `Quiescence.has_outcome` — `outcome is not None` for **any**
    origin — not on a state tag (R-G) and not on `decide_refresh`'s narrower `failed`.
    """
    return all(_row_is_quiet(row) for row in rows)


def relied(uid: Uid, rows: Iterable[Reliance], /) -> bool:
    """**Definition 54 / eq. 50.**

    Reads *installed* fibers' **committed** views (not their live targets), `m ≠ n`.
    Per-binding, not per-fiber (paper line 1899).

    Written as eq. 50 prints it, `∃m ≠ n, k ∈ d_m. installed_m(γ) ∧ ω_m(k) = n`: the
    quantifier runs over the row's **declared** keys and reads `ω_m` at each. In a well-formed
    state the conjunct `k ∈ d_m` is redundant — `ω_m` is total on `d_m` and valued nowhere else
    (Definition 63 clause 3), so `dom(row.committed) = row.inject` and iterating the view's own
    values gives the same answer. It is applied anyway because this is the premise
    `calculus.applicable("L-Unload")` reads, where fidelity to the printed equation is the whole
    point, and because it costs one membership test. **It makes one demand of whoever projects a
    `Reliance`** (`registry`, `inspection`, `calculus`): `inject` and `committed` must come from
    the same fiber at the same moment, `inject` being its `d_m` and not a filtered subset — a
    row projected with an empty `inject` and a full view reads as relied upon by nobody, and
    L-Unload's guard would stop guarding. `test_relied_reads_committed_not_target` pins both
    halves.
    """
    return any(
        row.uid != uid
        and row.installed
        and row.committed is not None
        and any((impl := row.committed.get(key)) is not None and impl.fiber.uid == uid for key in row.inject)
        for row in rows
    )


def relied_coarse(
    uid: Uid, provide: frozenset[Key[Any, Any]], realms: Realms, rows: Iterable[Reliance], /
) -> bool:
    """Paper line 1902's coarser test, `∃m ≠ n, k ∈ d_m. installed_m(γ) ∧ k ∈ p_n`.

    It needs three things `relied` does not: the candidate's own provision `p_n`, its realms
    (the coincidence is read at `(k, r)` pairs, §4.4 Isolation), and each row's declared keys
    `d_m` — which is why `Reliance` carries `inject`. Lines 1902-1903 state that the two
    readings coincide under O-Insert's single-source discipline; both compute from one row
    projection, so asserting the equality over random registries is mechanical.
    """
    mine = {key: realm_of(realms, key) for key in provide}
    return any(
        row.uid != uid
        and row.installed
        and any(key in mine and realm_of(row.realms, key) == mine[key] for key in row.inject)
        for row in rows
    )


def provided(store: Store, uid: Uid, /) -> frozenset[Key[Any, Any]]:
    """Algorithm 5's `provided(fiber)` helper (paper line 3216), used at Lines 19 and 25.

    The **dynamic** `dom(σ_n)` — the keys this fiber actually installed — not the static `p_n`
    (OD-15).

    The store is realm-keyed, so the keys come off the `Impl`s themselves: a conditional
    provision that never ran installed nothing and is drained on by nothing.

    **`binding_test` is the realm half that goes with it**, and `registry._provided_realms` is
    the same store pass with each binding's realm kept: this one is the key set alone, which is
    what `Runtime.remove`'s premise reads.
    """
    return frozenset(impl.key for impl in store.values() if impl.fiber.uid == uid)


@dataclass(frozen=True, slots=True)
class BindingTest:
    """Algorithm 3 Line 5's realm half, read at the realms some bindings occupy.

    `held` is those realms per key. They are also what `readers` is asked about, which is why
    this is a value rather than a closure.
    """

    held: Mapping[Key[Any, Any], frozenset[Realm]]

    @property
    def realms(self) -> frozenset[Realm]:
        """Every realm a binding in `held` occupies."""
        return frozenset[Realm]().union(*self.held.values())

    def __call__(self, candidate: Candidate, key: Key[Any, Any], /) -> bool:
        """Line 5's second conjunct, against the realms `key` is held at."""
        return realm_of(candidate.realms, key) in self.held.get(key, frozenset())


def binding_test(held: Mapping[Key[Any, Any], frozenset[Realm]], /) -> BindingTest:
    """**Algorithm 3 Line 5's realm half read at the provider's own bindings** (line 3293).

    The `NotifyTest` Algorithm 5 Lines 19 and 25 pass. `realm_test(fiber.ctx.realms(...))` is
    the wrong table there: the notifier is the provider itself, and a provision it installed
    through a derived context — `ctx.isolate(k, r).set(k, v)`, §9.8's blessed shape — does not
    sit at the realm the provider's *own* context resolves, so the realm test rejected exactly
    the dependents that hold the binding (§10.1). Line 5 is stated in the prose as "its
    declared key resolves to the same realm symbol as **the provider's**" (paper line 3293),
    and the provider's realm for a key is the one the context that issued the binding resolves
    — which is also the table `Context.set`'s own notify compares against, so the three sites
    now share one reading.

    `held` is that table, per key: a frozenset because one fiber may install one key through
    two derived contexts, at two realms, and both sets of dependents are its own.

    `realm_test` stays what `Runtime.notify` builds when no test is passed; nothing here
    replaces it.
    """
    return BindingTest(held)


def readers(realms: AbstractSet[Realm], rows: Iterable[Candidate], /) -> frozenset[Uid]:
    """The rows that resolve some declared key to one of `realms`, **whatever key changed there**.

    Not a line of Algorithm 3, whose Line 5 asks for a changed key in `fiber.inject`.
    Resolution does not ask that: two keys at one realm share one binding (Definition 24, paper
    line 1082), so a declaration of one is satisfied by the other's. Notified by key alone,
    such a row was never told the binding had arrived or gone, and sat ACTIVE on a withdrawn
    value, or INACTIVE with its dependency bound, with the composition quiet (Theorem 80).
    """
    return frozenset(
        row.uid for row in rows if any(realm_of(row.realms, key) in realms for key in row.inject)
    )


def plan_insert(
    provide: frozenset[Key[Any, Any]], realms: Realms, rows: Iterable[Claim], /
) -> None | ProvisionConflict:
    """**O-Insert's last premise** (`∀m. p ∩ p_m = ∅`) read at `(k, r)` pairs (§4.4 line 2927).

    A pure decision the shell consults before registering a fiber. `Context.use` calls it, and
    `calculus.applicable("O-Insert")` calls the same function, which is why the oracle and the
    shell cannot disagree about the premise.

    It **returns** the error rather than raising it, so the shell decides where the refusal
    surfaces (`Context.use` raises it synchronously, §2.4, filling both fibers in). The
    claimant is `None` and the holder is a uid: see the module docstring's first note.

    **Every row must be another fiber's.** O-Insert's premise is `∀m ∈ dom(F_γ). p ∩ p_m = ∅`
    over the registry the insertion is checked *against*, so there is no `m ≠ n` conjunct here
    and none is available: `Claim` is a projection of a registry row, and at the eager check
    (§2.4) the claimant has no row and no uid of its own to compare. A `Claim` carrying the
    claimant's own provision is therefore reported as a conflict with itself. That was a trap
    for §2.4's second re-check, and the wave-3 integration closed it in §2.4 and §1.10a by
    fixing the order: **the callback re-checks and only then inserts**, so the registry this
    function is handed never holds the inserting fiber's own row. (Filtering `row.uid !=
    fiber.uid` after an eager insert is the equivalent spelling and needs a filter this order
    does not.) `test_plan_insert_has_no_self_conjunct` pins the behaviour from this side.
    """
    claimed = {key: realm_of(realms, key) for key in provide}
    for row in rows:
        for key in row.provide:
            realm = realm_of(row.realms, key)
            if claimed.get(key) == realm:
                return ProvisionConflict(key, realm, row.uid, None)
    return None


def candidates(
    keys: AbstractSet[Key[Any, Any]], rows: Iterable[Candidate], test: NotifyTest
) -> frozenset[Uid]:
    """**Algorithm 3 Lines 2-9** as a pure filter. `test` is required and has no default.

    **This function applies `key in candidate.inject` itself; `test` is Line 5's second
    conjunct only** (settled at wave 2, §1.7). Line 5 is a conjunction — `key ∈ fiber.inject`
    **and** `fiber.ctx[@@isolate][key] = ctx[@@isolate][key]` — and Algorithm 7 Line 18
    substitutes its own predicate "in place of **the realm test** of Algorithm 3", naming the
    second conjunct. So the declaration test belongs in this loop, where it holds for every
    caller and nothing passed in can drop it; `composition.affected` deliberately carries no
    membership conjunct for the same reason.

    `test` is still required and has no default: a `NotifyTest` is handed only a `Candidate`
    and a `Key`, so a default built here could not see the notifying context's realms and the
    realm discipline lines 3292-3294 rely on would go silently missing. The inner `break`
    (Line 8) is realized by returning a *set* of uids: one refresh per fiber per notification
    however many keys match.

    Lines 3-4's two loops are the comprehension below, and the whole registry is iterated
    unfiltered by lifecycle state: line 3142's appeal to "`refresh`'s idempotence renders a
    neutral change harmless" is only needed because `notify` may hand `refresh` a fiber that
    needs no change.
    """
    return frozenset(row.uid for row in rows if any(key in row.inject and test(row, key) for key in keys))


def realm_test(origin: Realms, /) -> NotifyTest:
    """**Algorithm 3 Line 5's realm half**, as the closure `Runtime.notify` passes.

    `lambda cand, key: realm_of(cand.realms, key) == realm_of(origin, key)` — pure, and the
    one place the paper's own default lives, so a reader looking for Line 5's realm test finds
    it under its own name rather than inside a shell method.

    **The `key in cand.inject` conjunct is not here**: it is `candidates`' own (settled at wave
    2, §1.7), which is what makes this function and `composition.affected` interchangeable at
    `candidates`' `test` parameter — the substitution Algorithm 7 Line 18 performs.

    `origin` is the **notifying** context's realm table, which is why this is a closure: Line 5
    compares `fiber.ctx[@@isolate][key]` against `ctx[@@isolate][key]`, and nothing a
    `NotifyTest` is handed names the notifier.
    """

    def same_realm(candidate: Candidate, key: Key[Any, Any], /) -> bool:
        """Algorithm 3 Line 5's second conjunct, against the notifier's table."""
        return realm_of(candidate.realms, key) == realm_of(origin, key)

    return same_realm


def decide_refresh(
    *, target: Target | NoTarget, recorded: Target | NoTarget, in_flight: bool, failed: bool, installed: bool
) -> Refresh:
    """**Algorithm 5 Lines 2-11.**

    `"none"` = Line 3 alone (idempotence: `target == recorded`); `"record"` = Line 4 then Line
    5 (target updated, no task — the inertial no-op); `"load"` = Lines 6-8; `"unload"` =
    Lines 9-11.

    **`installed` is `θ ≠ 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` (Lemma 59(4)), and it is what keeps Lines 6-8 to L-Begin's
    own premise** (§11.2). Table 1 gives L-Begin the premise `θ_n = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` and L-Leave the
    premise `θ_n = 𝖠𝖼𝗍𝗂𝗏𝖾` with **no premise on the new target** — so an installed fiber whose
    target moved leaves service first, whatever it moved to, and re-enters `reload` through
    Lines 32-34's chain. That is the same route `decide_reload_exit` takes at a transition's
    exit, "regardless of whether the new target is ⊥ or a different set of providers" (paper
    line 3221). Lines 6-11 as printed branch on the target alone, which is sound only while no
    reachable state holds an installed fiber whose target has moved to a *different* non-⊥ one;
    §11.2 gives the public sequence that does (two keys at one shared realm, Definition 24), and
    without this argument it took a second L-Begin on a fiber whose first episode's inverses had
    not run — two `ω`s and two `apply`s on one accumulator, which Lemma 59(2) forbids.

    It is consulted **after** `in_flight` and `failed`, so neither of those answers changes: a
    fiber mid-transition still records and a failed fiber still records for ever (R-G). And it
    does not touch the ⊥ case, so `"unload"` out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` stays exactly as unreachable
    (and as unguarded) as §2.5 leaves it.

    **`failed` is `origin == "iteration"`, not `outcome is not None`** (paper line 2910
    withholds re-entry from "an effect function that raised", and a `RecoveryFailed` from an
    inverse is not that). **A failed fiber returns `"record"`, never `"none"`:** Line 4 is
    unconditional once Line 3's guard passes, so a failed fiber keeps recording what it would
    be running against. `failed=True` collapses **both** the `"load"` and the `"unload"`
    branches to `"record"` — not an extra rule but the consequence of R-G: a failed fiber is
    already INACTIVE holding nothing (Corollary 69), so there is no deactivation left to
    perform and spawning one would be an L-Leave out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, which no rule permits.

    **Line 3's guard is consulted before `failed`, and that order is the content of the
    branch table.** "A failed fiber returns `"record"`, never `"none"`" is said of a fiber
    whose target *moved*; a failed fiber whose target is unchanged still answers `"none"`,
    because Line 4's write is unconditional only "once Line 3's guard passes" (§2.5a L4).
    Checking `failed` first would cost `refresh` its idempotence, which is what lets `notify`
    hand it the whole registry (paper line 3142).

    The comparison is `==` and not `is`: two equal targets recomputed at two notifications are
    distinct `frozendict`s, while `NoTarget` is a sentinel that equals nothing but itself, so
    `frozendict()` against `NoTarget` is a real change in both directions (R-D).
    """
    if target == recorded:
        return "none"
    if in_flight or failed:
        return "record"
    if installed or target is NoTarget:
        return "unload"
    return "load"


def decide_reload_exit(
    *, target: Target | NoTarget, started_against: Target | NoTarget, raised: bool, stale: bool = False
) -> ReloadExit:
    """**Algorithm 5 Lines 17-23.**

    `"active"` only when equal and nothing raised; `"chain_unload"` otherwise, "regardless of
    whether the new target is ⊥ or a different set of providers" (paper line 3221). A raise
    forces `"chain_unload"` (§4.4 Failure: "a raise exits `Reloading` by the route of an
    aborting L-Divert whose premise on the target view is dropped").

    **`stale` says the committed view no longer holds** (not a line of the printed algorithm):
    some provider in it has left service, or has withdrawn the binding committed to. The target
    alone cannot say so, being provider uids: a provider that withdrew and installed afresh
    while this load ran leaves it as it was, and lines 3277-3279 name that round trip as how a
    replacement propagates. Landing ACTIVE on the withdrawn value is a quiet state no load from
    scratch reaches (Theorem 80).
    """
    if raised or stale:
        return "chain_unload"
    if target == started_against:
        return "active"
    return "chain_unload"


def decide_unload_exit(
    *, target: Target | NoTarget, outcome: BaseException | None, origin: Origin
) -> UnloadExit:
    """**Algorithm 5 Lines 29-34.**

    `"inactive"` when `target is NoTarget`, or when an outcome of origin `"iteration"` is
    carried; `"chain_reload"` otherwise — **including when the only outcome is a `"recovery"`
    failure and the target has meanwhile returned**. There is no third branch: under R-G a
    failure is INACTIVE plus an outcome, and it is an *iteration's* raise that withholds the
    chain back into reload (paper line 2909).
    """
    if target is NoTarget:
        return "inactive"
    if outcome is not None and origin == "iteration":
        return "inactive"
    return "chain_reload"


def resolve_access[V](frames: Iterable[Frame], key: Key[V, Any], /) -> Impl[V]:
    """**Algorithm 6 Lines 3-7** as a pure walk over an already-materialized chain.

    Returns the `Impl` (the caller reads `.value`, applying the key's `view` if it declares
    one — OD-5), so the read goes *through* the shared record, per R-C. Raises
    `InactiveAccess` (Line 5) or `UndeclaredAccess` (Line 6); never returns a sentinel (paper
    line 3330: the proxy "enforces the coeffect specification `d` at the point of use", in
    contrast to `ctx.get`, which "never fails").

    The three tests are in Algorithm 6's own order, and that order is load-bearing twice over.
    A committed binding wins over the same frame's declaration (Line 4 before Line 5), so a
    loaded fiber reads its own dependency rather than raising; and the declaration test runs
    before the root test (Line 5 before Line 6), so the root declaring an uncommitted key is an
    `InactiveAccess`. A frame that **neither** commits nor declares the key is climbed past
    (Line 7), so `UndeclaredAccess` means "no fiber from the accessor up to the root declares
    this key", not "the accessing fiber did not" (§2.6).

    `Frame` carries a uid rather than a fiber, so that is what the error names: the declaring
    frame's for Line 5, and for Line 6 the first frame's, the accessor whose `inject` is missing
    the key, not the root where the walk gave up.

    **A frame of another realm answers neither test** (not a line of the printed algorithm). Its
    view and its declaration were resolved at its own `ρ`, so at the accessing context they are
    not `k` at all (Definition 24): Lines 4 and 5 are skipped and the walk climbs on. Without it
    an isolated subtree reads through its ancestors everything the isolation was drawn against.
    """
    accessor: Uid | None = None
    for frame in frames:
        accessor = frame.uid if accessor is None else accessor
        committed = frame.committed if frame.same_realm else None
        if committed is not None and key in committed:
            return cast(Impl[V], committed[key])
        if frame.same_realm and key in frame.inject:
            raise InactiveAccess(key, frame.uid)
        if frame.is_root:
            break
    raise UndeclaredAccess(key, accessor)
