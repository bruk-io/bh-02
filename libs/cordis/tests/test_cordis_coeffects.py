"""§3.2: Definitions 19-27 and Algorithm 2's decisions - `realm_of`'s diagonal default, `read`
returning the store's own `Impl`, `plan_set`'s two preconditions, `plan_unset` against the
captured realm (OD-4), the right-biased `derive_metadata`/`effective_metadata` merge,
`satisfies`, Definition 22's `classify`, and eq. 31's `apply_operation` lift.

Unit tests: every function under test is pure (`cordis.coeffects` names no inverse and builds
none), so every fixture here is a plain value or one of `conftest`'s fakes used as a value
builder - no I/O, no runtime, no task.
"""

from typing import Any

import pytest
from libs.cordis.tests.conftest import BUS, CACHE, DB, LOG, FakeContext, FakeFiber, FakeHost

from cordis import AlreadyProvided, Impl, Key, Operation, Realm, Store, UndeclaredProvision
from cordis.coeffects import (
    apply_operation,
    classify,
    derive_metadata,
    derive_realm,
    effective_metadata,
    installed_at,
    plan_set,
    plan_unset,
    read,
    realm_of,
    satisfies,
)


def _producer(host: FakeHost, *keys: Key[Any, Any]) -> FakeFiber:
    """A fiber instantiated and registered as a provider of `keys`, with its own context."""
    fiber = FakeFiber(uid=host.fresh_uid(), provide=frozenset(keys))
    ctx = FakeContext(host, fiber)
    fiber.own_ctx = ctx
    fiber.own_parent = ctx
    host.registry[fiber.uid] = fiber
    return fiber


def _impl(key: Key[Any, Any], value: Any, fiber: FakeFiber, /) -> Impl[Any]:
    """An `Impl` as `ctx.set`'s callback would build one, held by the given fiber."""
    return Impl(key, value, fiber, fiber.ctx)


class _Sum:
    """A toy `Monoid[int]`, laws kept by construction (`+` is associative with identity 0).

    **Commutative on purpose, and not enough on its own**: `merge(a, b) == merge(b, a)` for
    every `a, b`, so a test built only on `_Sum` cannot tell a right-biased merge from a
    left-biased one — swapping the operands in `derive_metadata`/`effective_metadata` would
    still pass it. `_Trail` below is what a right-bias claim is actually tested against.
    """

    empty = 0

    def merge(self, left: int, right: int, /) -> int:
        return left + right


class _Trail:
    """A **non-commutative** `Monoid[tuple[str, ...]]`: concatenation.

    `merge(a, b) != merge(b, a)` whenever `a != b`, which is what lets a test distinguish
    "`ν` takes priority" (line 3175's right bias) from its mirror image.
    """

    empty: tuple[str, ...] = ()

    def merge(self, left: tuple[str, ...], right: tuple[str, ...], /) -> tuple[str, ...]:
        return left + right


METERED: Key[str, int] = Key("metered", metadata=_Sum())
"""A key declaring a commutative metadata monoid, for the empty-defaulting cases."""

TRAILED: Key[str, tuple[str, ...]] = Key("trailed", metadata=_Trail())
"""A key declaring a non-commutative metadata monoid, for the right-bias claim itself."""

UNMETERED: Key[str, str] = Key("unmetered")
"""A key declaring no metadata monoid, for the degenerate `derive_metadata` overwrite."""


# --- `realm_of` (Definition 24) ------------------------------------------------------------


def test_default_realm_is_the_keys_own_realm() -> None:
    """A key outside `dom(ρ)` resolves to its own realm.

    Renamed at wave 2 from `test_default_realm_is_the_key`, which encoded the paper-literal
    `R ⊇ K` reading (`ρ(k) = k`, the key used as its own realm) that §1.4 ruled *against*: the
    port takes the field-based diagonal, `realms.get(key) or key.own_realm`. The old name and
    this assertion disagreed by one step, and §4.1's own statement of the Definition 24 row
    always read "resolves to its own realm", so the name was the thing that was wrong.
    """
    assert realm_of(frozendict(), DB) is DB.own_realm


def test_realm_of_resolves_an_isolated_key() -> None:
    tenant = Realm("tenant-a")
    realms = derive_realm(frozendict(), DB, tenant)
    assert realm_of(realms, DB) is tenant


def test_realm_of_leaves_other_keys_at_their_own_diagonal() -> None:
    tenant = Realm("tenant-a")
    realms = derive_realm(frozendict(), DB, tenant)
    assert realm_of(realms, CACHE) is CACHE.own_realm


def test_the_diagonal_is_per_key_object_not_per_name(host: FakeHost) -> None:
    """The cost of the reading U3 owns, pinned rather than left to be rediscovered.

    `realm_of` resolves the default through `Key.own_realm`, a field drawn per *object*, while
    `Key` equality and hashing are by `name` alone (§1.2). So two separately-written `Key("db")`
    are **one** key to `inject`, `satisfies` and every table keyed by `Key`, and still resolve
    to **two** store slots — which is why "one `Key` object per name, shared" is a requirement
    on every composition and not a style note. The paper-literal `R ⊇ K` alternative
    (`realms.get(key) or key`, with the key used as its own realm) differs exactly here: realm
    identity would then be key identity, which is name equality, and the second `read` below
    would answer with the first key's binding instead of `None`. Once the key *is* isolated,
    name equality takes over under either reading and both objects resolve alike.
    """
    one: Key[str, Any] = Key("db")
    two: Key[str, Any] = Key("db")
    assert one == two
    assert hash(one) == hash(two)

    producer = _producer(host, one)
    installed = frozendict({realm_of(frozendict(), one): _impl(one, "postgres", producer)})

    assert read(installed, frozendict(), one) is not None
    assert read(installed, frozendict(), two) is None  # the cost: two slots for one name

    shared = Realm("shared")
    realms = derive_realm(frozendict(), one, shared)
    assert realm_of(realms, two) is shared


# --- `read` (Definition 25's `get`, never-failing) -----------------------------------------


def test_read_never_fails_on_an_absent_binding() -> None:
    assert read(frozendict(), frozendict(), DB) is None


def test_read_returns_the_store_s_own_impl_by_reference(host: FakeHost) -> None:
    """R-C: the answer is the shared `Impl`, not a copy of its value."""
    producer = _producer(host, DB)
    impl = _impl(DB, "postgres", producer)
    store = frozendict({DB.own_realm: impl})

    got = read(store, frozendict(), DB)

    assert got is impl


def test_read_resolves_through_an_isolated_realm(host: FakeHost) -> None:
    tenant = Realm("tenant-a")
    producer = _producer(host, DB)
    impl = _impl(DB, "tenant-postgres", producer)
    store = frozendict({tenant: impl})
    realms = derive_realm(frozendict(), DB, tenant)

    assert read(store, realms, DB) is impl
    # the key's own (diagonal) realm is untouched by the isolation
    assert read(store, frozendict(), DB) is None


def test_two_keys_sharing_a_realm_share_one_binding(host: FakeHost) -> None:
    """Paper line 1082, and what makes the store **realm-keyed** rather than `(key, realm)`-keyed.

    `CACHE` is isolated onto the realm `DB` is already bound at, so `read(CACHE)` answers with
    `DB`'s own `Impl` — Definition 24's mechanism. A `(key, realm)`-keyed store would hand the
    two keys independent bindings and return `None` here (§1.2b's `Store`).
    """
    producer = _producer(host, DB)
    impl = _impl(DB, "postgres", producer)
    store = frozendict({DB.own_realm: impl})
    realms = derive_realm(frozendict(), CACHE, DB.own_realm)

    got = read(store, realms, CACHE)

    assert got is not None
    assert got is impl
    assert got.key is DB  # the binding is the *provider's*, reached through the shared realm


# --- `plan_set` (Definition 20's precondition + Definition 48's containment) ---------------


def test_preconditions(host: FakeHost) -> None:
    """Def 19/20: `read` absent is `None`, never a raise; `set` twice refuses with no mutation.

    The matrix row this answers spans two layers. The decision — a refusal returned as a value,
    with neither table written — is here; that the refusal *reaches the caller* with no task
    spawned and that no notify fires are `..._context.py`'s
    `test_precondition_raises_to_the_caller` and `test_derived_operations_are_silent`, because
    `coeffects` has no runtime to notify and names no inverse.
    """
    store = frozendict()
    realms = frozendict()
    producer = _producer(host, DB)

    # absent key: `read` never fails (paper line 3329-3330)
    assert read(store, realms, DB) is None

    # the first `set` resolves cleanly, with nothing in the store yet
    resolved = plan_set(store, realms, DB, producer.provide)
    assert resolved is DB.own_realm

    # install it, exactly as `ctx.set`'s callback would once `plan_set` clears it
    impl = _impl(DB, "postgres", producer)
    installed = frozendict({DB.own_realm: impl})

    # a second `set` on the now-occupied realm refuses...
    refused = plan_set(installed, realms, DB, producer.provide)
    assert isinstance(refused, AlreadyProvided)
    assert refused.key is DB
    assert refused.realm is DB.own_realm
    assert refused.provider is producer

    # ...having mutated nothing: the store `plan_set` was handed is exactly what it returns to
    assert installed[DB.own_realm] is impl
    assert installed == frozendict({DB.own_realm: impl})


def test_plan_set_refuses_a_key_outside_provide(host: FakeHost) -> None:
    """Def 48, `dom(σ_n) ⊆ p_n`: a key outside the fiber's own `provide` is refused."""
    producer = _producer(host, DB)  # does not declare CACHE

    refused = plan_set(frozendict(), frozendict(), CACHE, producer.provide)

    assert isinstance(refused, UndeclaredProvision)
    assert refused.key is CACHE


def test_plan_set_resolves_through_isolation(host: FakeHost) -> None:
    tenant = Realm("tenant-a")
    realms = derive_realm(frozendict(), DB, tenant)
    producer = _producer(host, DB)

    resolved = plan_set(frozendict(), realms, DB, producer.provide)

    assert resolved is tenant


def test_plan_set_already_provided_names_the_occupying_fiber(host: FakeHost) -> None:
    holder = _producer(host, DB)
    claimant = _producer(host, DB)
    store = frozendict({DB.own_realm: _impl(DB, "postgres", holder)})

    refused = plan_set(store, frozendict(), DB, claimant.provide)

    assert isinstance(refused, AlreadyProvided)
    assert refused.provider is holder


def test_plan_set_refuses_a_second_key_isolated_onto_an_occupied_realm(host: FakeHost) -> None:
    """Definition 20's precondition is `ρ(k) ∉ dom(σ)`, not `k ∉ dom(σ)` (paper line 971).

    Every other `AlreadyProvided` case here sets the *same* key twice, which a `(key, realm)`-keyed
    reading of the precondition would also refuse. This one cannot pass under that reading:
    `CACHE` is a different key, isolated onto the realm `DB` already occupies, and the refusal
    names the attempting key at the shared realm with the *holder's* fiber.
    """
    holder = _producer(host, DB)
    claimant = _producer(host, CACHE)
    store = frozendict({DB.own_realm: _impl(DB, "postgres", holder)})
    realms = derive_realm(frozendict(), CACHE, DB.own_realm)

    refused = plan_set(store, realms, CACHE, claimant.provide)

    assert isinstance(refused, AlreadyProvided)
    assert refused.key is CACHE
    assert refused.realm is DB.own_realm
    assert refused.provider is holder


# --- `plan_unset` (Algorithm 2 Line 10, against the realm captured at install, OD-4) --------


def test_plan_unset_removes_the_captured_realm(host: FakeHost) -> None:
    producer = _producer(host, DB)
    impl = _impl(DB, "postgres", producer)
    store = frozendict({DB.own_realm: impl, CACHE.own_realm: _impl(CACHE, "x", producer)})

    result = plan_unset(store, DB.own_realm, producer.uid)

    assert DB.own_realm not in result
    assert CACHE.own_realm in result  # every other realm untouched
    assert isinstance(result, frozendict)  # the table stays frozen for the shared lineage
    assert DB.own_realm in store  # the input is left as it stands


def test_plan_unset_uses_the_captured_realm_not_the_current_resolution(host: FakeHost) -> None:
    """OD-4 (a) against (b), which is the whole point of the `realm` parameter.

    The binding was installed at the diagonal; `isolate` then moved `DB` to a fresh realm on
    the same lineage. Withdrawing against **the realm captured at install** removes what was
    installed, which is Theorem 16's locality. The second half is what (b) — Definition 25's
    `λ(ρ',σ'). (ρ', σ' ∖ ρ'(k))` read naively, re-resolving through the *current* `ρ` — would
    do instead: nothing, leaving the provision installed for good. (b) is not expressible
    against this signature at all, which is the design's point; this records the gap it closes,
    so a `Context.set` that re-resolves on disposal has a test to answer to.
    """
    producer = _producer(host, DB)
    store = frozendict({DB.own_realm: _impl(DB, "postgres", producer)})
    realms = derive_realm(frozendict(), DB, Realm("tenant-a"))

    captured = plan_unset(store, DB.own_realm, producer.uid)
    assert DB.own_realm not in captured

    re_resolved = plan_unset(store, realm_of(realms, DB), producer.uid)
    assert re_resolved is store
    assert DB.own_realm in re_resolved


def test_plan_unset_is_a_noop_on_an_absent_realm(host: FakeHost) -> None:
    store: Store = frozendict()
    producer = _producer(host, DB)

    result = plan_unset(store, DB.own_realm, producer.uid)

    assert result is store


def test_plan_unset_is_a_noop_when_another_provider_now_holds_the_slot(host: FakeHost) -> None:
    """A withdrawal against a realm a *different* provider has since taken is a no-op."""
    first = _producer(host, DB)
    second = _producer(host, DB)
    new_impl = _impl(DB, "replacement", second)
    store = frozendict({DB.own_realm: new_impl})

    # `first`'s own uid no longer matches who holds the slot
    result = plan_unset(store, DB.own_realm, first.uid)

    assert result is store
    assert result[DB.own_realm] is new_impl


# --- `installed_at` (OD-4(a) refined to follow Algorithm 7 Lines 13-14) --------------------


def test_installed_at_answers_the_realm_the_install_was_captured_at(host: FakeHost) -> None:
    """The ordinary case has to answer the captured realm, or this would be OD-4(b)."""
    producer = _producer(host, DB)
    impl = _impl(DB, "postgres", producer)
    store = frozendict({DB.own_realm: impl, CACHE.own_realm: _impl(CACHE, "x", producer)})

    assert installed_at(store, impl) is DB.own_realm


def test_installed_at_follows_an_install_a_splice_moved(host: FakeHost) -> None:
    """§11: Algorithm 7 Lines 13-14 re-key one `Impl` between slots, and the inverse follows it.

    Lines 13-14 are a move of the record itself (`Loader._splice` pops the old slot and writes
    the same object at the new one), so for a provider that pinned the realm it installed at —
    the one shape that reaches the splice loop with work to do — the captured realm and the slot
    the binding sits in part company for good. Answering by the install's own identity is what
    keeps Corollary 69 true for it: `plan_unset` at the captured realm alone withdrew nothing.
    """
    producer = _producer(host, DB)
    impl = _impl(DB, "postgres", producer)
    spliced = Realm("gamma")
    store = frozendict({spliced: impl})  # the slot Lines 13-14 moved it to

    assert installed_at(store, impl) is spliced
    assert installed_at(store, impl) is not DB.own_realm


def test_installed_at_distinguishes_two_installs_of_one_key_by_one_fiber(host: FakeHost) -> None:
    """Why it is the `Impl` and not `(provider, key)`.

    One fiber may install one key at two realms, through two derived contexts
    (`ctx.isolate(k, r).set(k, v)` twice) — `plan_set`'s precondition is per `(key, realm)`, so
    neither refuses the other. A `(provider, key)` search over the store cannot tell those two
    installs apart and would withdraw whichever it met first; the records can.
    """
    producer = _producer(host, DB)
    here, there = _impl(DB, "one", producer), _impl(DB, "two", producer)
    tenant = Realm("tenant-a")
    store = frozendict({DB.own_realm: here, tenant: there})

    assert installed_at(store, here) is DB.own_realm
    assert installed_at(store, there) is tenant


def test_installed_at_is_none_for_an_install_the_store_no_longer_holds(host: FakeHost) -> None:
    """A second disposal, or a slot a different provider has taken, has nothing to withdraw."""
    producer = _producer(host, DB)
    impl = _impl(DB, "postgres", producer)

    assert installed_at(frozendict(), impl) is None
    other = _impl(DB, "replacement", _producer(host, DB))
    assert installed_at(frozendict({DB.own_realm: other}), impl) is None


# --- `derive_realm` (Definition 25's `isolate`, no precondition) ---------------------------


def test_derive_realm_has_no_precondition_and_reassigns() -> None:
    first = Realm("first")
    second = Realm("second")

    realms = derive_realm(frozendict(), DB, first)
    realms = derive_realm(realms, DB, second)  # reassigned, not refused

    assert realm_of(realms, DB) is second


def test_derive_realm_leaves_the_input_table_untouched() -> None:
    before = derive_realm(frozendict(), DB, Realm("first"))
    after = derive_realm(before, CACHE, Realm("second"))

    assert CACHE not in before
    assert realm_of(before, CACHE) is CACHE.own_realm
    assert CACHE in after


def test_the_derived_tables_stay_frozen() -> None:
    """§1.4's sharing rule needs these tables immutable: a `Context` overlay a caller could
    mutate in place would reach every context that defers to it, which is the one thing the
    overlay rule exists to make impossible. `frozendict | dict` is a `frozendict`; `dict |
    frozendict` is not, so the direction is load-bearing and pinned here."""
    assert isinstance(derive_realm(frozendict(), DB, Realm("x")), frozendict)
    assert isinstance(derive_metadata(frozendict(), METERED, 1), frozendict)
    assert isinstance(derive_metadata(frozendict(), UNMETERED, "x"), frozendict)


# --- `derive_metadata` / `effective_metadata` (Definition 26/27, right-biased merge) -------


def test_derive_metadata_merges_right_biased_with_priority_to_the_new_value() -> None:
    """`ι(k) ⊕_k ν`, with `ν` the **right** operand — discriminated against a non-commutative
    monoid, where swapping the merge's operands would reverse the trail and fail this."""
    intercepts = derive_metadata(frozendict(), TRAILED, ("first",))
    intercepts = derive_metadata(intercepts, TRAILED, ("second",))

    assert intercepts[TRAILED] == ("first", "second")


def test_derive_metadata_defaults_the_absent_side_to_the_monoid_s_empty() -> None:
    intercepts = derive_metadata(frozendict(), METERED, 5)

    assert intercepts[METERED] == 5  # 0 (empty) ⊕ 5


def test_derive_metadata_without_a_monoid_overwrites() -> None:
    """A key declaring no `Monoid` has no `⊕_k`; `ν` simply overwrites."""
    intercepts = derive_metadata(frozendict(), UNMETERED, "first")
    intercepts = derive_metadata(intercepts, UNMETERED, "second")

    assert intercepts[UNMETERED] == "second"


def test_effective_metadata_merges_declared_and_intercepted_right_biased() -> None:
    """`d(k) ⊕_k ι(k)`, with `ι(k)` the **right** operand (line 1018-1019: the context-carried
    metadata can override the component's declaration) — discriminated the same way."""
    intercepts = derive_metadata(frozendict(), TRAILED, ("ctx",))

    assert effective_metadata(intercepts, ("decl",), TRAILED) == ("decl", "ctx")


def test_effective_metadata_defaults_both_absent_sides_to_empty() -> None:
    assert effective_metadata(frozendict(), None, METERED) == 0


def test_effective_metadata_defaults_only_the_declared_side() -> None:
    intercepts = derive_metadata(frozendict(), METERED, 10)

    assert effective_metadata(intercepts, None, METERED) == 10


def test_effective_metadata_defaults_only_the_intercepted_side() -> None:
    assert effective_metadata(frozendict(), 10, METERED) == 10


def test_effective_metadata_without_a_monoid_takes_the_intercept() -> None:
    """The degenerate `⊕_k` (no `Monoid` declared) is still **right-biased**: `ι(k)` wins.

    This is the branch `derive_metadata`'s overwrite is the mirror of, and the only arm of
    `effective_metadata` the monoid cases cannot reach — a left-biased mistake here would
    return the declaration and nothing else in this file would notice.
    """
    intercepts = derive_metadata(frozendict(), UNMETERED, "ctx")

    assert effective_metadata(intercepts, "decl", UNMETERED) == "ctx"


def test_effective_metadata_without_a_monoid_falls_back_to_the_declaration() -> None:
    assert effective_metadata(frozendict(), "decl", UNMETERED) == "decl"


def test_effective_metadata_without_a_monoid_or_a_declaration_is_none() -> None:
    """There is no `ε_k` to default to when the key declares no monoid, so both sides absent is
    `None` — total, as every `Context.get` that feeds a `view` needs it to be."""
    assert effective_metadata(frozendict(), None, UNMETERED) is None


def test_derive_metadata_chains_three_merges_in_write_order() -> None:
    """Three successive `intercept`s compose left-to-right - `((ε ⊕ a) ⊕ b) ⊕ c` - which a
    non-commutative monoid tells apart from any other grouping or ordering of the three."""
    intercepts = derive_metadata(frozendict(), TRAILED, ("a",))
    intercepts = derive_metadata(intercepts, TRAILED, ("b",))
    intercepts = derive_metadata(intercepts, TRAILED, ("c",))

    assert intercepts[TRAILED] == ("a", "b", "c")


# --- `satisfies` (eq. 22) and `classify` (Definition 22) -----------------------------------


def _pair(key: Key[Any, Any], realm: Realm | None = None) -> tuple[Key[Any, Any], Realm]:
    return (key, realm if realm is not None else key.own_realm)


def test_satisfies_is_the_subset_relation() -> None:
    provided = frozenset({_pair(DB), _pair(CACHE)})

    assert satisfies(provided, frozenset({_pair(DB)}))
    assert satisfies(provided, frozenset({_pair(DB), _pair(CACHE)}))
    assert not satisfies(provided, frozenset({_pair(DB), _pair(LOG)}))


def test_satisfies_the_empty_specification_always_holds() -> None:
    assert satisfies(frozenset(), frozenset())
    assert satisfies(frozenset({_pair(DB)}), frozenset())


def test_satisfies_reads_the_pair_and_not_the_key_alone() -> None:
    """§4.4 reads eq. 22 at `(k, r)` pairs, and that is what makes isolation visible to it: a
    key provided in *another* realm does not satisfy a specification resolved to the diagonal."""
    tenant = Realm("tenant-a")
    elsewhere = frozenset({_pair(DB, tenant)})

    assert not satisfies(elsewhere, frozenset({_pair(DB)}))
    assert satisfies(elsewhere, frozenset({_pair(DB, tenant)}))


def test_classification_is_total() -> None:
    """Definition 22: `notify_d` is activating, deactivating or neutral - exactly, and no
    fourth case, over every combination of satisfaction before and after."""
    inject = frozenset({_pair(DB), _pair(CACHE)})
    unsatisfied = frozenset({_pair(DB)})  # missing CACHE
    satisfied = frozenset({_pair(DB), _pair(CACHE)})

    assert classify(unsatisfied, satisfied, inject) == "activating"
    assert classify(satisfied, unsatisfied, inject) == "deactivating"
    assert classify(satisfied, satisfied, inject) == "neutral"
    assert classify(unsatisfied, unsatisfied, inject) == "neutral"

    # a change entirely outside `inject` is neutral regardless of direction
    outside = frozenset({_pair(BUS)})
    assert classify(frozenset(), outside, inject) == "neutral"


def test_classification_follows_a_realm_move_in_both_directions() -> None:
    """The same binding moved to another realm is a *loss* of satisfaction at the pair the
    specification names, which is how Algorithm 7's reassignment reaches `notify_d` at all."""
    tenant = Realm("tenant-a")
    inject = frozenset({_pair(DB)})
    at_diagonal = frozenset({_pair(DB)})
    at_tenant = frozenset({_pair(DB, tenant)})

    assert classify(at_diagonal, at_tenant, inject) == "deactivating"
    assert classify(at_tenant, at_diagonal, inject) == "activating"


def test_classification_of_an_empty_specification_is_always_neutral() -> None:
    """`σ ⊧ ∅` holds at every state, so a component declaring nothing is never notified — the
    companion to R-D, where `inject = {}` gives a real (falsy) target rather than ⊥."""
    assert classify(frozenset(), frozenset(), frozenset()) == "neutral"
    assert classify(frozenset(), frozenset({_pair(DB)}), frozenset()) == "neutral"
    assert classify(frozenset({_pair(DB)}), frozenset(), frozenset()) == "neutral"


def test_classification_result_is_always_one_of_the_three_literals() -> None:
    inject = frozenset({_pair(DB)})
    for before in (frozenset(), frozenset({_pair(DB)})):
        for after in (frozenset(), frozenset({_pair(DB)})):
            assert classify(before, after, inject) in ("activating", "deactivating", "neutral")


# --- `apply_operation` (Definition 29/eq. 31's lift) ----------------------------------------


_INCREMENT: Operation[int, int, int] = Operation(
    "increment",
    lambda step, value: (value + step, lambda v: v - step, value),
)
"""`a(x)(v) = (v + x, λv'. v' - x, v)`: increments by `x`, inverse decrements, outcome is the
pre-increment value - exercising all three constituents eq. 31 names."""


def test_apply_operation_updates_only_the_bound_realm(host: FakeHost) -> None:
    producer = _producer(host, DB, CACHE)
    db_impl = _impl(DB, 10, producer)
    cache_impl = _impl(CACHE, "untouched", producer)
    store = frozendict({DB.own_realm: db_impl, CACHE.own_realm: cache_impl})

    new_store, _inverse, outcome = apply_operation(_INCREMENT, 5, store, DB.own_realm)

    assert new_store[DB.own_realm].value == 15
    assert outcome == 10  # the pre-increment value
    # "the lift... leaves every other key as it stands" (paper lines 1079-1080)
    assert new_store[CACHE.own_realm] is cache_impl


def test_apply_operation_preserves_the_impl_s_identity_fields(host: FakeHost) -> None:
    producer = _producer(host, DB)
    impl = _impl(DB, 10, producer)
    store = frozendict({DB.own_realm: impl})

    new_store, _inverse, _outcome = apply_operation(_INCREMENT, 5, store, DB.own_realm)

    updated = new_store[DB.own_realm]
    assert updated.key is DB
    assert updated.fiber is producer
    assert updated.ctx is impl.ctx
    assert updated is not impl  # a fresh `Impl`, the old one untouched


def test_apply_operation_s_inverse_restores_the_value(host: FakeHost) -> None:
    producer = _producer(host, DB)
    store = frozendict({DB.own_realm: _impl(DB, 10, producer)})

    new_store, inverse, _outcome = apply_operation(_INCREMENT, 5, store, DB.own_realm)
    restored = inverse(new_store)

    assert restored[DB.own_realm].value == 10


def test_apply_operation_s_inverse_reads_the_later_store_not_the_captured_one(
    host: FakeHost,
) -> None:
    """OD-4's discipline: the inverse closes over the realm, not a snapshotted `Impl` - a
    second operation applied before the first unwinds is still correctly reverted."""
    producer = _producer(host, DB)
    store = frozendict({DB.own_realm: _impl(DB, 10, producer)})

    after_first, inverse_first, _ = apply_operation(_INCREMENT, 5, store, DB.own_realm)
    after_second, inverse_second, _ = apply_operation(_INCREMENT, 3, after_first, DB.own_realm)
    assert after_second[DB.own_realm].value == 18

    undone_second = inverse_second(after_second)
    assert undone_second[DB.own_realm].value == 15
    undone_first = inverse_first(undone_second)
    assert undone_first[DB.own_realm].value == 10


def test_apply_operation_requires_a_bound_realm(host: FakeHost) -> None:
    """eq. 31 is "defined when `k ∈ dom(σ)`", and the port states the precondition as the
    `KeyError` the lookup raises — a lift against an unbound realm is a caller error, not a
    silently-installed binding (which `set`, and only `set`, is allowed to make)."""
    producer = _producer(host, CACHE)
    store = frozendict({CACHE.own_realm: _impl(CACHE, "x", producer)})

    with pytest.raises(KeyError):
        apply_operation(_INCREMENT, 5, store, DB.own_realm)


def test_apply_operation_s_inverse_requires_the_realm_to_still_be_bound(host: FakeHost) -> None:
    """eq. 31's inverse is `λσ'. σ'[k ↦ g(σ'(k))]`, so it is partial on the same side as the
    forward: against a store the binding has since been withdrawn from it raises rather than
    reinstalling one. Pinned so a reader does not read the raise as a lost inverse — the
    withdrawal's own inverse, not this one, is what puts the binding back."""
    producer = _producer(host, DB)
    store = frozendict({DB.own_realm: _impl(DB, 10, producer)})

    after, inverse, _outcome = apply_operation(_INCREMENT, 5, store, DB.own_realm)
    withdrawn = plan_unset(after, DB.own_realm, producer.uid)

    with pytest.raises(KeyError):
        inverse(withdrawn)


def test_apply_operation_returns_a_frozen_store(host: FakeHost) -> None:
    """R-C: the value store is shared by reference across a whole lineage, so a lift that
    handed back a mutable `dict` would give its caller a table every context defers to."""
    producer = _producer(host, DB)
    store = frozendict({DB.own_realm: _impl(DB, 10, producer)})

    after, inverse, _outcome = apply_operation(_INCREMENT, 5, store, DB.own_realm)

    assert isinstance(after, frozendict)
    assert isinstance(inverse(after), frozendict)


def test_apply_operation_does_not_mutate_its_input_store(host: FakeHost) -> None:
    producer = _producer(host, DB)
    impl = _impl(DB, 10, producer)
    store = frozendict({DB.own_realm: impl})

    apply_operation(_INCREMENT, 5, store, DB.own_realm)

    assert store[DB.own_realm] is impl
    assert store[DB.own_realm].value == 10
