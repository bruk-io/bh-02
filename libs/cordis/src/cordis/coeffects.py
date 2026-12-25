"""The pure coeffect algebra (DESIGN.md §1.4, paper §3.2 and Algorithm 2's decisions).

The tables themselves (`Store`, `Realms`, `Intercepts`, `Impl`) are declared in `model`; this
module is the pure *functions* over them. It names no inverse and builds none — a binding plan
is values, not effects.

**The one sharing rule, named here because five separate constructions depend on it.** The
value store is **shared by reference across a whole context lineage**; the realm, interception
and delimiter tables are **per-`Context` overlays resolved through the parent chain** — a child
holds only the entries it itself set and defers everything else to its parent.

That is not the copy-on-derive rule a first reading suggests, and the difference is
load-bearing: Algorithm 7's whole mechanism is that "a delimiter is written on a context and
inherited by its descendants" (paper lines 3436-3437), so eq. 64 holds only if Line 6's fresh
tag and Line 8's `ρ'`, both written on a context that already has descendants, are visible
*through* those descendants. With copied frozendicts they are not: `affected` misclassifies
every context derived before the reassignment, and a nested entry's realm never moves.

**`UndeclaredProvision`'s missing fiber (upstream issue, recorded here and in the unit's
report).** `plan_set`'s signature (DESIGN.md §1.4 / §5 U3 row) takes `provide:
AbstractSet[Key]` — the attempting fiber's declared provision set — but not the fiber object
itself, while `errors.UndeclaredProvision.__init__` takes `(key, fiber, /)` and renders the
fiber in its message. `AlreadyProvided`'s `provider` is recoverable from the store (the
*existing* binding's `Impl.fiber`), but nothing in scope here names the *new* fiber attempting
an undeclared provision. `plan_set` below constructs `UndeclaredProvision(key, None)` rather
than invent a fiber; the caller (`Context.set`, U11) holds `self.fiber` and is the right place
to re-raise with it if the degraded message is not acceptable.
"""

import dataclasses
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from typing import Any, Literal, cast

from cordis.errors import AlreadyProvided, UndeclaredProvision
from cordis.keys import Key, Operation, Pair, Realm, Uid
from cordis.model import Impl, Intercepts, Realms, Store

__all__ = [
    "Notify",
    "apply_operation",
    "classify",
    "derive_metadata",
    "derive_realm",
    "effective_metadata",
    "installed_at",
    "plan_set",
    "plan_unset",
    "read",
    "realm_of",
    "satisfies",
]

Notify = Literal["activating", "deactivating", "neutral"]
"""Definition 22's three outcomes."""


def apply_operation[V, X, B](
    op: Operation[V, X, B], arg: X, store: Store, realm: Realm, /
) -> tuple[Store, Callable[[Store], Store], B]:
    """The lift `a_Σ(x)(σ)` of eq. 31, defined when the realm is bound.

    Typing an operation of `k` on `𝒱_k` "is what confines it to the binding at `k`: the lift
    reads and writes that binding and leaves every other key as it stands" (paper lines
    1079-1080) — the confinement Definition 55, Lemma 57 and Theorems 43/47/68 all consume.
    The port ships the lift and adds no `Context` method that invokes it (Table 2 has no such
    member), so confinement is a standing author obligation; exposing it is X-9.

    Defined when `realm` is bound in `store` (`store[realm]` raises `KeyError` otherwise, the
    same precondition eq. 31 states). The inverse closes over `realm` alone (OD-4's discipline),
    reading whatever `Impl` the *later* store holds there rather than the one captured here, so
    it composes correctly as one step of a larger accumulator. The inverse is partial on the
    same side as the forward: against a store the binding has since been withdrawn from it
    raises, because eq. 31's `λσ'. σ'[k ↦ g(σ'(k))]` needs `k ∈ dom(σ')` and reinstalling a
    binding is `set`'s job, not an operation's.

    **One fact whoever builds X-9 needs, because it is not eq. 31's to state.** `Impl` is
    frozen, so `σ[k ↦ v]` is realized as a *fresh* record at the realm — which means the new
    value is read by a later `read` of the returned store and **not** through a dependent's
    already-written `fiber.committed`, since that holds the record this call replaced (R-C,
    paper line 1829). The in-place mutation line 3277 calls unobserved is a mutation of the
    bound *value*, which is visible through the shared record; a lift is not. So an X-9
    `ctx.perform` over a value its dependents read through `committed` owes them either an
    `Impl`-level commit or a `notify`, and neither is decided here. **It also owes `installed_at`
    a word** (§11): `Context.set`'s inverse finds what it installed by the `Impl`'s own identity,
    so a lift applied to a live binding through an X-9 `ctx.perform` would leave that inverse
    unable to find it and silently withdraw nothing. X-9 must commit the replacement *at* the
    slot in a way the `set` that installed it can still follow — or hand the lift the install's
    own record rather than a fresh one. Nothing in the port calls this function today (it has no
    caller in `src/`, by design), so the obligation is X-9's and not a live hazard.
    """
    impl = store[realm]
    value, revert, outcome = op.act(arg, impl.value)
    forward = store | {realm: dataclasses.replace(impl, value=value)}

    def inverse(later: Store, /) -> Store:
        later_impl = later[realm]
        return later | {realm: dataclasses.replace(later_impl, value=revert(later_impl.value))}

    return forward, inverse, outcome


def realm_of(realms: Realms, key: Key[Any, Any], /) -> Realm:
    """`ρ(k)`, with the `k ∉ dom(ρ) ⇒ ρ(k) = k` default (Definition 24).

    A **pure read**: `realms.get(key) or key.own_realm`. The diagonal is one stable object per
    key because `Key.own_realm` is a field created at construction, not a cache written into a
    frozen dataclass on first use.

    Read `cordis.keys`' module docstring before writing this: that field is per *object*, so
    `ρ` is not a function of the key and a composition must share one `Key` per name. `DESIGN.md`
    §1.2 records the alternative paper line 950's `R ⊇ K` licenses — `realms.get(key) or key`,
    the key used as its own realm — with what it costs. This unit owns the choice.
    """
    return realms.get(key) or key.own_realm


def read[V](store: Store, realms: Realms, key: Key[V, Any], /) -> Impl[V] | None:
    """`get(k)` of Definition 25 as the **never-failing** lookup (paper lines 3329-3330).

    Algorithm 2 Lines 1-3. Returns the store's own `Impl`, by reference (R-C).
    """
    return store.get(realm_of(realms, key))


def plan_set[V](
    store: Store,
    realms: Realms,
    key: Key[V, Any],
    provide: AbstractSet[Key[Any, Any]],
    /,
) -> Realm | AlreadyProvided | UndeclaredProvision:
    """Definition 25's `set` precondition **and** Definition 48's `dom(σ_n) ⊆ p_n`, as one decision.

    Returns the resolved realm or the error that refuses it; Algorithm 2 Lines 5-7. The shell
    calls it **synchronously inside `ctx.set`, before any effect is registered**, so Definition
    19's "a violated precondition is signalled as an error producing no transition" actually
    reaches the caller.

    Checks Definition 48's containment first — it needs no store lookup and names the
    attempting fiber's own declaration, not another fiber's state — then Definition 20's
    `ρ(k) ∉ dom(σ)` against the realm `key` resolves to. Neither branch mutates `store` or
    `realms`; both are read, never written.
    """
    if key not in provide:
        return UndeclaredProvision(key, None)
    realm = realm_of(realms, key)
    held = store.get(realm)
    if held is not None:
        return AlreadyProvided(key, realm, held.fiber)
    return realm


def installed_at(store: Store, installed: Impl[Any], /) -> Realm | None:
    """**The slot one install occupies now**, by the `Impl`'s own identity, or `None` for an
    install the store no longer holds anywhere (§11).

    OD-4(a) rules that `set`'s inverse withdraws "the realm captured at install" — Algorithm 2
    Line 6 reads `ρ(k)` once, inside the callback, and Line 10's `delete` closes over that one
    local. Algorithm 7 Lines 13-14 then **move** an install between slots, so for the one
    provider shape the splice loop exists for — one that pins the realm it installs at and so
    does not reinstall at `ρ'` (§9.8) — the captured realm and the slot the binding sits in
    diverge, permanently, once Algorithm 7's window has closed. Withdrawing at the captured
    realm alone then withdrew nothing: the provider reached INACTIVE with its accumulator run
    and empty while its binding stood in the store, which is Corollary 69 false, and O-Remove's
    `dom(σ_n) = ∅` premise could never hold again — so `Loader.revise`, §4.4 Configuration's
    composite and failure's **only** exit, raised for that entry for ever.

    This is a refinement of OD-4(a) and not a move to OD-4(b): it answers the captured realm
    whenever nothing has moved the install, so the case OD-4 was ruled on — `isolate` called on
    the same lineage between the `set` and its disposal, which rewrites what the issuing context
    *resolves* and moves no binding — is unaffected. What it adds is "and follow it if the
    splice moved it", which is "remove what I installed" read at the install rather than at a
    realm symbol. It is **not** a `(provider, key)` search: a fiber may legally install one key
    at two realms through two derived contexts, so `(provider, key)` cannot tell those two
    installs apart while the `Impl` can.
    """
    for realm, held in store.items():
        if held is installed:
            return realm
    return None


def plan_unset(store: Store, realm: Realm, provider: Uid, /) -> Store:
    """`σ ∖ ρ(k)`, Algorithm 2 Line 10, at the realm the install occupies (OD-4, `installed_at`).

    A no-op if the slot now holds another provider's `Impl`.
    """
    held = store.get(realm)
    if held is None or held.fiber.uid != provider:
        return store
    return frozendict({r: v for r, v in store.items() if r != realm})


def derive_realm(realms: Realms, key: Key[Any, Any], realm: Realm, /) -> Realms:
    """`isolate(k, r) = (ρ[k ↦ r], σ)`, Definition 25.

    **No precondition** — "a key already isolated is reassigned rather than refused" (line 972).
    """
    return realms | {key: realm}


def derive_metadata[M](intercepts: Intercepts, key: Key[Any, M], metadata: M, /) -> Intercepts:
    """`intercept(k, ν) = (ι[k ↦ ι(k) ⊕_k ν], σ)`, Definition 27.

    A **merge**, right-biased: `ν` takes priority (paper lines 3175-3176).

    `ι(k)` is total by Definition 26 ("empty, `ε_k`, by default"), so the absent side reads as
    `key.metadata.empty` rather than failing. A key declaring no `Monoid` (`key.metadata is
    None`) has no `⊕_k` to merge with, so `ν` simply overwrites — the degenerate monoid whose
    `merge` always returns its right argument, which is the overwrite §1.4's OD-5 already
    licenses for a key with no `view` either.
    """
    monoid = key.metadata
    if monoid is None:
        return intercepts | {key: metadata}
    current = intercepts.get(key, monoid.empty)
    return intercepts | {key: monoid.merge(current, metadata)}


def effective_metadata[M](intercepts: Intercepts, declared: Any | None, key: Key[Any, M], /) -> M:
    """`d(k) ⊕_k ι(k)` of Definition 27, defaulting the absent side to `ε_k`.

    `ι(k)` takes priority on a conflict (line 3175's right-biased merge), which is why it is
    the *right* operand of `monoid.merge`.
    """
    monoid = key.metadata
    if monoid is None:
        return cast(M, intercepts.get(key, declared))
    left = monoid.empty if declared is None else declared
    right = intercepts.get(key, monoid.empty)
    return monoid.merge(left, right)


def satisfies(provided: AbstractSet[Pair], inject: AbstractSet[Pair], /) -> bool:
    """`σ ⊧ d` (eq. 22): `∀k ∈ d. k ∈ dom(σ)`, read at `(key, realm)` pairs."""
    return all(pair in provided for pair in inject)


def classify(before: AbstractSet[Pair], after: AbstractSet[Pair], inject: AbstractSet[Pair], /) -> Notify:
    """`notify_d(σ, σ')` (Definition 22).

    Shipped and tested as the *classification law* Algorithm 3's dispatch filter answers to;
    the runtime itself relies on `refresh`'s idempotence instead (paper line 3142).
    """
    was = satisfies(before, inject)
    now = satisfies(after, inject)
    if not was and now:
        return "activating"
    if was and not now:
        return "deactivating"
    return "neutral"
