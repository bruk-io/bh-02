"""Definition 81, the five-way per-field dispatch in the paper's order with `rebuild`
short-circuiting, the keyed child diff, `resolve_names` raising `UnknownKey` on a typo,
`realms_for`'s two scoping rules, and Algorithm 7's plan with `NoProvider` for an unbound old
slot.
"""

import dataclasses
import json
from typing import Any

import pytest
from libs.cordis.tests.conftest import FakeContext, FakeFiber, FakeHost

from cordis import Candidate, Impl, Key, Realm, Store, UnknownKey
from cordis.composition import (
    ChildChange,
    Entry,
    IsolationPatch,
    NoProvider,
    RealmMove,
    Splice,
    Tree,
    affected,
    applied_after,
    format_tree,
    parse_tree,
    plan_isolation,
    plan_splice,
    realms_for,
    reconcile_children,
    reconcile_entry,
    resolve_names,
    tree_from_data,
)

# --- Definition 81 -----------------------------------------------------------------------


def test_entry_is_a_faithful_specification() -> None:
    """All six fields; the support set (Definition 74) reads only `disabled`, `url` (which
    selects the component declaring `d`/`p`) and the tree position (`π`) — `isolate`,
    `intercept` and `config` change how a fiber runs, never which fibers end up loaded."""
    names = {field.name for field in dataclasses.fields(Entry)}
    assert names == {"id", "url", "isolate", "intercept", "config", "disabled"}

    base = Entry(id="e", url="pkg:e")
    richer = Entry(
        id="e",
        url="pkg:e",
        isolate=frozendict({"db": True}),
        intercept=frozendict({"db": "meta"}),
        config={"y": 2},
    )
    # dataclass equality is over all six fields, so these differ...
    assert base != richer
    # ...but none of the three support-set fields (id, url, disabled) moved, so the dispatch
    # never reaches `rebuild`, `enable` or `disable`.
    assert reconcile_entry(base, richer) == ("realms", "metadata", "config")


# --- §5.2.1's five-way dispatch -----------------------------------------------------------


def test_reconcile_dispatch() -> None:
    """The five-way per-field dispatch, in the paper's own order, `rebuild` short-circuiting."""
    base = Entry(id="e", url="pkg:thing")

    assert reconcile_entry(base, base) == ()
    assert reconcile_entry(base, Entry(id="other", url=base.url)) == ("rebuild",)
    assert reconcile_entry(base, Entry(id=base.id, url="pkg:other")) == ("rebuild",)

    isolated = Entry(id=base.id, url=base.url, isolate=frozendict({"db": True}))
    assert reconcile_entry(base, isolated) == ("realms",)

    intercepted = Entry(id=base.id, url=base.url, intercept=frozendict({"db": "meta"}))
    assert reconcile_entry(base, intercepted) == ("metadata",)

    configured = Entry(id=base.id, url=base.url, config={"x": 1})
    assert reconcile_entry(base, configured) == ("config",)

    disabled = Entry(id=base.id, url=base.url, disabled=True)
    assert reconcile_entry(base, disabled) == ("disable",)
    assert reconcile_entry(disabled, base) == ("enable",)

    everything = Entry(
        id=base.id,
        url=base.url,
        isolate=frozendict({"db": True}),
        intercept=frozendict({"db": "meta"}),
        config=1,
        disabled=True,
    )
    assert reconcile_entry(base, everything) == ("realms", "metadata", "config", "disable")

    # a rebuild beats every other field changing at once
    assert reconcile_entry(base, Entry(id="other", url="pkg:other", disabled=True)) == ("rebuild",)


def test_group_keyed_diff() -> None:
    """A group's config update is a keyed diff over child ids: create, remove, update, with
    an updated child re-entering `reconcile_entry`."""
    a = Entry(id="a", url="pkg:a")
    b = Entry(id="b", url="pkg:b")
    c = Entry(id="c", url="pkg:c")

    old = (a, b)
    updated_b = Entry(id="b", url="pkg:b", config=2)
    new = (updated_b, c)  # a removed, b updated (config), c created

    diff = reconcile_children(old, new)
    kinds = {change.id: change.kind for change in diff}
    assert kinds == {"a": "remove", "b": "update", "c": "create"}

    update = next(change for change in diff if change.id == "b")
    assert update.old == b
    assert update.new == updated_b
    assert update.changes == ("config",)

    create = next(change for change in diff if change.id == "c")
    assert create.old is None
    assert create.new == c

    remove = next(change for change in diff if change.id == "a")
    assert remove.new is None
    assert remove.old == a


def test_group_keyed_diff_reorder_only_is_inert() -> None:
    """Reordering the child list, with no field of any child changed, is a keyed diff over
    ids, so it produces no changes at all — the diff drives the reconciliation, not the
    list's position."""
    a = Entry(id="a", url="pkg:a")
    b = Entry(id="b", url="pkg:b")
    assert reconcile_children((a, b), (b, a)) == ()
    assert reconcile_children((a, b), (a, b)) == ()


def test_group_keyed_diff_recurses_into_a_rebuild() -> None:
    """An updated surviving child re-enters the *same* per-field dispatch, so a child whose
    `url` changed comes back as a `rebuild` — short-circuiting the config change beside it,
    which is the recursion the group diff exists for rather than a second dispatch of its own.
    """
    old = Entry(id="a", url="pkg:a", config=1)
    new = Entry(id="a", url="pkg:a-v2", config=2)

    # asserted as the whole value rather than field by field: `ChildChange` is what §1.11 hands
    # the loader, so a field it stopped filling in is a defect an attribute check would miss
    assert reconcile_children((old,), (new,)) == (
        ChildChange(kind="update", id="a", old=old, new=new, changes=("rebuild",)),
    )


# --- applied_after: the record of what a round did ----------------------------------------


def test_applied_after_records_the_entries_the_round_brought_up() -> None:
    """§11: the applied-tree record is the plan restricted to what the loader actually holds.

    Four rules in one call, because they are one decision: a planned entry the loader holds is
    applied; a planned entry it does **not** hold is dropped, so the next round diffs the
    creation it still is; a planned entry that is `disabled` is applied although it declares no
    fiber (line 3423); and an entry the plan dropped but whose record is still held is kept, at
    the **record's** value, so a retraction that raised part way is diffed again rather than
    forgotten.
    """
    held = Entry(id="held", url="pkg:a")
    missing = Entry(id="missing", url="pkg:b")
    off = Entry(id="off", url="pkg:c", disabled=True)
    stale = Entry(id="stale", url="pkg:d", config=1)
    gone = Entry(id="gone", url="pkg:e")

    planned = {"": (held, missing, off)}
    applied = {"": (held, missing, stale, gone)}

    assert applied_after(planned, applied, {"held": held, "stale": stale}) == {"": (held, off, stale)}


def test_applied_after_keeps_an_entry_whose_arm_never_moved_it() -> None:
    """§11.8: a planned entry is recorded at **the value its record was realized with**.

    The record's `entry` is written by the member that realized it, so an arm of the round that
    raised or was cancelled part way leaves the id held at the value it was already at. Recording
    the *planned* value there — which id presence alone cannot tell apart, the id being held
    before and after any update — is what made a cancelled update's own tree diff as unchanged
    for ever afterwards. The clean case is unaffected: the two values agree.
    """
    realized = Entry(id="a", url="pkg:a", config="old")
    planned = {"": (Entry(id="a", url="pkg:a", config="new"),)}

    assert applied_after(planned, {"": (realized,)}, {"a": realized}) == {"": (realized,)}
    # And the same round once the arm has finished: the record carries the planned value.
    done = Entry(id="a", url="pkg:a", config="new")
    assert applied_after(planned, {"": (realized,)}, {"a": done}) == {"": (done,)}


def test_applied_after_is_the_plan_for_a_round_that_applied_cleanly() -> None:
    """The clean case has to be an identity, or every round would re-diff its own work.

    A path whose list comes out empty is dropped rather than kept as `()`, so the result
    compares equal to the flattened tree itself — which is what `Loader.apply` wrote before the
    record was computed against reality.
    """
    a = Entry(id="a", url="pkg:a")
    b = Entry(id="b", url="pkg:b")
    planned = {"": (a,), "sub/": (b,)}

    assert applied_after(planned, {}, {"a": a, "b": b}) == planned
    # Nothing held at all: the whole plan refused, so nothing is recorded as applied.
    assert applied_after(planned, {}, {}) == {}


# --- resolve_names: total over the entry's named keys, UnknownKey on a typo ---------------


def test_resolve_names_is_total_over_the_entrys_named_keys() -> None:
    db: Key[Any, Any] = Key("db")
    entry = Entry(
        id="e",
        url="pkg:e",
        isolate=frozendict({"db": True}),
        intercept=frozendict({"db": "meta"}),
    )
    isolate, intercept = resolve_names(entry, {"db": db}.get)
    assert isolate == frozendict({db: True})
    assert intercept == frozendict({db: "meta"})


def test_resolve_names_raises_unknown_key_on_a_typo() -> None:
    """A typo in an entry's `isolate` raises `UnknownKey` naming the entry, rather than
    silently reassigning nothing."""
    entry = Entry(id="my-entry", url="pkg:e", isolate=frozendict({"dbb": True}))
    with pytest.raises(UnknownKey) as excinfo:
        resolve_names(entry, {"db": Key("db")}.get)
    assert "my-entry" in str(excinfo.value)
    assert "dbb" in str(excinfo.value)
    assert excinfo.value.name == "dbb"
    assert excinfo.value.entry is entry


def test_resolve_names_checks_intercept_too() -> None:
    entry = Entry(id="my-entry", url="pkg:e", intercept=frozendict({"nope": 1}))
    with pytest.raises(UnknownKey):
        resolve_names(entry, {"db": Key("db")}.get)


# --- realms_for: the two scoping rules, over the resolved keys ----------------------------


def test_realms_for_two_scoping_rules_and_the_no_op_cases() -> None:
    local_key: Key[Any, Any] = Key("a")
    shared_key: Key[Any, Any] = Key("b")
    untouched_key: Key[Any, Any] = Key("c")
    skipped_key: Key[Any, Any] = Key("d")
    entry = Entry(
        id="entry-1",
        url="pkg:e",
        isolate=frozendict({"a": True, "b": "shared-name", "d": False}),
    )
    local_calls: list[tuple[str, Key[Any, Any]]] = []
    shared_calls: list[str] = []
    local_realm, shared_realm = Realm("local"), Realm("shared")

    def local(entry_id: str, key: Key[Any, Any], /) -> Realm:
        local_calls.append((entry_id, key))
        return local_realm

    def shared(name: str, /) -> Realm:
        shared_calls.append(name)
        return shared_realm

    realms = realms_for(entry, {local_key, shared_key, untouched_key, skipped_key}, local, shared)

    assert set(realms) == {local_key, shared_key}
    # which factory's realm landed at which key, not just that each was called once: `Realm`
    # equality is identity (OD-14), so these two assertions are the rules themselves.
    assert realms[local_key] is local_realm
    assert realms[shared_key] is shared_realm
    assert local_calls == [("entry-1", local_key)]
    assert shared_calls == ["shared-name"]


def test_realms_for_is_ordered_by_key_name() -> None:
    """The table's insertion order is stable from run to run, although `keys` is a set whose
    own iteration order is a string hash's."""
    keys = {Key[Any, Any](name) for name in ("c", "a", "b")}
    entry = Entry(id="e", url="pkg:e", isolate=frozendict({"a": True, "b": True, "c": True}))
    realms = realms_for(entry, keys, lambda _id, _key: Realm("l"), Realm)
    assert [key.name for key in realms] == ["a", "b", "c"]


# --- Table 2's Impl, reachable from a store slot with no registry lookup -----------------


def test_impl_carries_its_provider() -> None:
    """`store[ρ(k)].fiber.ctx` is reachable from a store slot with no registry lookup."""
    host = FakeHost()
    provider_fiber = FakeFiber(uid=host.fresh_uid())
    provider_ctx = FakeContext(host, provider_fiber)
    provider_fiber.own_ctx = provider_ctx
    provider_fiber.own_parent = provider_ctx

    realm = Realm("r")
    impl = Impl(Key("k"), "v", provider_fiber, provider_ctx)
    store: Store = frozendict({realm: impl})

    assert store[realm].fiber.ctx is provider_ctx


# --- Algorithm 7's plan: provider_tag, the splice condition, affected --------------------


def _impl_at(host: FakeHost, key: Key[Any, Any], value: Any) -> tuple[Impl[Any], FakeFiber, FakeContext]:
    fiber = FakeFiber(uid=host.fresh_uid())
    ctx = FakeContext(host, fiber)
    fiber.own_ctx = ctx
    fiber.own_parent = ctx
    return Impl(key, value, fiber, ctx), fiber, ctx


def _no_fresh() -> object:
    """A `fresh` that fails the test if `plan_isolation` draws from it.

    Every test below that supplies a tag through `tags` passes this, so `d₁`'s source is
    pinned: an implementation that ignored `tags` and drew its own tag would be reported here
    instead of quietly producing a tag that happens to match, which is what a `fresh` returning
    the same object as `tags[key]` would hide.
    """
    pytest.fail("plan_isolation drew a fresh tag for a key `tags` already supplies")


def test_plan_isolation_computes_delta_against_the_default_realm() -> None:
    """Δ is computed over the two realm overlays' *resolved* values (a key absent from an
    overlay defaults to its own diagonal realm, Definition 24) — not over their raw domains."""
    moved: Key[Any, Any] = Key("moved")
    untouched: Key[Any, Any] = Key("untouched")
    old_realm = Realm("old")
    same_realm = Realm("same")

    fresh_tags = iter(object() for _ in range(10))
    patch = plan_isolation(
        frozendict({moved: old_realm, untouched: same_realm}),
        frozendict({untouched: same_realm}),  # `moved` dropped: defaults to its own realm
        frozendict(),
        frozendict(),
        lambda: next(fresh_tags),
    )

    assert patch.delta == frozenset({moved})
    assert untouched not in patch.diff
    move = patch.diff[moved]
    assert move.old is old_realm
    assert move.new is moved.own_realm


def test_absent_provider_tag() -> None:
    """`provider_tag` is `NoProvider` when the old realm slot is unbound, and `plan_splice`/
    `affected` then treat the provider as not satisfying `own`."""
    key: Key[Any, Any] = Key("k")
    old_realm, new_realm = Realm("old"), Realm("new")
    store: Store = frozendict()  # nothing bound at the old realm

    patch = plan_isolation(
        frozendict({key: old_realm}),
        frozendict({key: new_realm}),
        frozendict(),  # nothing to read a tag from either
        store,
        lambda: object(),
    )

    move = patch.diff[key]
    assert move.provider_tag is NoProvider
    assert plan_splice(patch, store) == ()

    test = affected(patch)
    # a dependent that was never derived from the entry's isolate scope agrees with the
    # (non-owning) provider, so it is correctly classified as unaffected.
    outside = Candidate(uid=1, inject=frozendict(), realms=frozendict({key: old_realm}), tags=frozendict())
    assert test(outside, key) is False


def test_splice_condition() -> None:
    """Algorithm 7 Lines 10-14: the binding moves exactly when the provider satisfies `own`
    and the old slot is occupied while the new one is not.

    `own` is realized by the one mechanism Algorithm 7 actually uses (lines 3465-3468): the
    caller writes the entry's fresh delimiter tag *before* calling `plan_isolation` — here,
    directly onto the provider's own context, since the entry is itself the provider — and
    `plan_isolation` reads the provider's tag live, through the store slot, with no registry
    lookup. A provider whose context never received that write reads its own (unrelated,
    pre-existing) tag and is correctly classified as not owning.
    """
    key: Key[Any, Any] = Key("k")
    old_realm, new_realm = Realm("old"), Realm("new")
    host = FakeHost()
    impl, _provider, provider_ctx = _impl_at(host, key, "v")
    store: Store = frozendict({old_realm: impl})

    owning_tag = object()
    # Line 6, realized: the entry writes its fresh tag onto its own context *before* Line 7
    # reads it back through the provider — here the same object, since the entry provides
    # the key it is isolating.
    provider_ctx.tags[key] = owning_tag
    owning_patch = plan_isolation(
        frozendict({key: old_realm}),
        frozendict({key: new_realm}),
        frozendict({key: owning_tag}),
        store,
        _no_fresh,
    )
    assert plan_splice(owning_patch, store) == (Splice(key=key, old=old_realm, new=new_realm),)

    # a provider whose context was never written to (a pre-existing, unrelated tag, or none
    # at all) does not satisfy `own`, regardless of what the entry's own fresh tag is.
    other_impl, _other_provider, other_ctx = _impl_at(host, key, "v")
    other_ctx.tags[key] = object()  # some *other*, unrelated delimiter
    other_store: Store = frozendict({old_realm: other_impl})
    separated_patch = plan_isolation(
        frozendict({key: old_realm}),
        frozendict({key: new_realm}),
        frozendict({key: object()}),
        other_store,
        _no_fresh,
    )
    assert plan_splice(separated_patch, other_store) == ()

    # occupying the destination also blocks the move, even when the provider owns it
    occupied_store: Store = frozendict({old_realm: impl, new_realm: impl})
    occupied_patch = plan_isolation(
        frozendict({key: old_realm}),
        frozendict({key: new_realm}),
        frozendict({key: owning_tag}),
        occupied_store,
        _no_fresh,
    )
    assert plan_splice(occupied_patch, occupied_store) == ()


def test_splice_condition_through_an_inherited_delimiter() -> None:
    """Eq. 64: the delimiter is written on the entry's context and *inherited by its
    descendants*, so a provider nested *under* the entry — not the entry's own fiber — still
    satisfies `own` once the entry's own context carries the fresh tag, with no copy at
    `derive_for` time involved."""
    key: Key[Any, Any] = Key("k")
    old_realm, new_realm = Realm("old"), Realm("new")
    host = FakeHost()
    entry_fiber = FakeFiber(uid=host.fresh_uid())
    entry_ctx = FakeContext(host, entry_fiber)
    entry_fiber.own_ctx = entry_ctx
    entry_fiber.own_parent = entry_ctx

    provider_fiber = FakeFiber(uid=host.fresh_uid())
    provider_ctx = entry_ctx.derive_for(provider_fiber)  # a child, not a copy (§1.4)
    provider_fiber.own_ctx = provider_ctx
    provider_fiber.own_parent = entry_ctx

    impl = Impl(key, "v", provider_fiber, provider_ctx)
    store: Store = frozendict({old_realm: impl})

    fresh_tag = object()
    entry_ctx.tags[key] = fresh_tag  # written on the entry's context only...
    patch = plan_isolation(
        frozendict({key: old_realm}),
        frozendict({key: new_realm}),
        frozendict({key: fresh_tag}),
        store,
        _no_fresh,
    )
    # ...and inherited by the provider's derived context with no write of its own.
    assert plan_splice(patch, store) == (Splice(key=key, old=old_realm, new=new_realm),)


def test_affected_own_separation() -> None:
    """Algorithm 7 Lines 15-17's `own`-separation test: where `own` agrees on the dependent
    and the provider, both move or neither does (unaffected); where it separates them, the
    dependent's visibility flips (affected); a dependent resolving the key in neither realm
    is dropped regardless."""
    key: Key[Any, Any] = Key("k")
    other_key: Key[Any, Any] = Key("other")
    old_realm, new_realm = Realm("old"), Realm("new")
    host = FakeHost()
    impl, _provider, provider_ctx = _impl_at(host, key, "v")
    store: Store = frozendict({old_realm: impl})

    entry_tag = object()
    provider_ctx.tags[key] = entry_tag  # the provider owns it: same write it inherits/holds
    patch = plan_isolation(
        frozendict({key: old_realm}),
        frozendict({key: new_realm}),
        frozendict({key: entry_tag}),
        store,
        _no_fresh,
    )
    test = affected(patch)

    owning_dependent = Candidate(
        uid=2, inject=frozendict(), realms=frozendict({key: old_realm}), tags=frozendict({key: entry_tag})
    )
    assert test(owning_dependent, key) is False  # agrees with the (owning) provider: unaffected

    separated_dependent = Candidate(
        uid=3, inject=frozendict(), realms=frozendict({key: old_realm}), tags=frozendict({key: object()})
    )
    assert test(separated_dependent, key) is True  # disagrees: visibility flips

    # Line 17's membership is over **both** realms: a dependent already resolving the key in
    # s₂ is where the binding is arriving, so it gains or loses it on the same separation.
    at_the_new_realm = Candidate(
        uid=6, inject=frozendict(), realms=frozendict({key: new_realm}), tags=frozendict({key: object()})
    )
    assert test(at_the_new_realm, key) is True
    owning_at_the_new_realm = Candidate(
        uid=7, inject=frozendict(), realms=frozendict({key: new_realm}), tags=frozendict({key: entry_tag})
    )
    assert test(owning_at_the_new_realm, key) is False

    elsewhere = Candidate(
        uid=4, inject=frozendict(), realms=frozendict({key: Realm("elsewhere")}), tags=frozendict()
    )
    assert test(elsewhere, key) is False  # resolves the key in neither s1 nor s2

    unrelated_key = Candidate(
        uid=5, inject=frozendict(), realms=frozendict({other_key: old_realm}), tags=frozendict()
    )
    assert test(unrelated_key, other_key) is False  # not even in Δ


def test_affected_separates_the_other_way_round_too() -> None:
    """The inequality is symmetric: where the **provider** does not own the binding and the
    dependent does, the binding stays at `s₁` while the dependent moves to `s₂`, so the
    dependent loses it — affected — and a dependent that agrees with the staying provider is
    not. A test written only against an owning provider cannot tell the two apart."""
    key: Key[Any, Any] = Key("k")
    old_realm, new_realm = Realm("old"), Realm("new")
    host = FakeHost()
    impl, _provider, provider_ctx = _impl_at(host, key, "v")
    store: Store = frozendict({old_realm: impl})

    entry_tag = object()
    provider_ctx.tags[key] = object()  # the provider sits outside the entry's δ_k scope
    patch = plan_isolation(
        frozendict({key: old_realm}),
        frozendict({key: new_realm}),
        frozendict({key: entry_tag}),
        store,
        _no_fresh,
    )
    assert plan_splice(patch, store) == ()  # the binding stays where it is
    test = affected(patch)

    owning_dependent = Candidate(
        uid=2, inject=frozendict(), realms=frozendict({key: old_realm}), tags=frozendict({key: entry_tag})
    )
    assert test(owning_dependent, key) is True  # moves away from the binding it had

    agreeing_dependent = Candidate(
        uid=3, inject=frozendict(), realms=frozendict({key: old_realm}), tags=frozendict()
    )
    assert test(agreeing_dependent, key) is False  # neither moves: visibility unchanged


def test_plan_splice_and_affected_read_a_patch_handed_to_them() -> None:
    """§1.11 gives `plan_splice` and `affected` a **patch** parameter, not a pair of realm
    tables, so each one is drivable with no `plan_isolation` in the picture — which is what
    the loader needs when it keeps the plan from pass 1 and applies it after Line 8, and what
    lets Lines 10-14 and Lines 15-17 be read against `diff[k]` directly, as the paper writes
    them.

    So this builds the `IsolationPatch` and its `RealmMove` by hand and asserts both halves of
    Algorithm 7 off it: the `d₁ = d₂` splice (Line 12) and the `own`-separation test (Line 17).
    Driving them through `plan_isolation` cannot show this — a patch it did not build would
    never be exercised, and the two functions' own contract would rest on their one caller.
    """
    key: Key[Any, Any] = Key("k")
    old_realm, new_realm = Realm("old"), Realm("new")
    host = FakeHost()
    impl, _provider, _provider_ctx = _impl_at(host, key, "v")
    store: Store = frozendict({old_realm: impl})
    entry_tag = object()

    owned = IsolationPatch(
        delta=frozenset({key}),
        # d₂ = d₁: the provider was derived within the entry's δ_k scope, so the binding is the
        # entry's own and moves with it
        diff=frozendict(
            {key: RealmMove(old=old_realm, new=new_realm, entry_tag=entry_tag, provider_tag=entry_tag)}
        ),
    )
    assert plan_splice(owned, store) == (Splice(key=key, old=old_realm, new=new_realm),)

    separated = IsolationPatch(
        delta=frozenset({key}),
        diff=frozendict(
            {key: RealmMove(old=old_realm, new=new_realm, entry_tag=entry_tag, provider_tag=object())}
        ),
    )
    assert plan_splice(separated, store) == ()

    # and Line 17 off the same two patches, which is the separation reversing with d₂
    at_old = frozendict({key: old_realm})
    owning = Candidate(uid=2, inject=frozendict(), realms=at_old, tags=frozendict({key: entry_tag}))
    assert affected(owned)(owning, key) is False
    assert affected(separated)(owning, key) is True

    # `NoProvider` is the third d₂ and reads as "does not own" in both halves (§1.11)
    unbound = IsolationPatch(
        delta=frozenset({key}),
        diff=frozendict(
            {key: RealmMove(old=old_realm, new=new_realm, entry_tag=entry_tag, provider_tag=NoProvider)}
        ),
    )
    assert plan_splice(unbound, frozendict()) == ()
    assert affected(unbound)(owning, key) is True


def test_plan_isolation_is_driven_in_two_passes() -> None:
    """Algorithm 7's Line 6 write precedes its Line 7 read, and that order is the mechanism:
    a tag drawn afresh and written on the entry's context is inherited by its descendants and
    by nothing else (eq. 64). `plan_isolation` is pure and cannot perform Line 6, so the
    caller does — and the plan only carries an `own` verdict once it has.

    This drives the protocol `plan_isolation`'s docstring states, end to end: a first pass
    decides `Δ` and draws the tags, the shell writes each tag onto the entry's own context,
    and a second pass over the same overlays reads the providers through the store again.
    """
    key: Key[Any, Any] = Key("k")
    old_realm, new_realm = Realm("old"), Realm("new")
    host = FakeHost()
    entry_fiber = FakeFiber(uid=host.fresh_uid())
    entry_ctx = FakeContext(host, entry_fiber)
    entry_fiber.own_ctx = entry_ctx
    entry_fiber.own_parent = entry_ctx

    provider_fiber = FakeFiber(uid=host.fresh_uid())
    provider_ctx = entry_ctx.derive_for(provider_fiber)  # nested under the entry
    provider_fiber.own_ctx = provider_ctx
    provider_fiber.own_parent = entry_ctx
    provider_ctx.tags[key] = object()  # a delimiter from some earlier reassignment
    store: Store = frozendict({old_realm: Impl(key, "v", provider_fiber, provider_ctx)})

    realms, new = frozendict({key: old_realm}), frozendict({key: new_realm})
    drawn: list[object] = []

    def fresh() -> object:
        tag = object()
        drawn.append(tag)
        return tag

    first = plan_isolation(realms, new, frozendict(), store, fresh)
    assert first.delta == frozenset({key})
    assert drawn == [first.diff[key].entry_tag]  # the tag came from `fresh`
    # read before the write, so the provider's live tag is its old one: no `own`, no move.
    assert first.diff[key].provider_tag is not first.diff[key].entry_tag
    assert plan_splice(first, store) == ()
    # ...and no candidate is classified either: the drawn tag is on no context yet, so every
    # reachable candidate reads a different one and agrees with the (non-owning) provider.
    classify = affected(first)
    for tags in (frozendict(), frozendict({key: provider_ctx.tag(key)})):
        reachable = Candidate(uid=9, inject=frozendict(), realms=frozendict({key: old_realm}), tags=tags)
        assert classify(reachable, key) is False

    # Line 6, performed by the shell between the passes: in place on the entry's own context,
    # which is what the provider's context inherits from (§2.7(3), no copy at derive_for).
    tag = first.diff[key].entry_tag
    provider_ctx.tags.pop(key)
    entry_ctx.tags[key] = tag

    second = plan_isolation(realms, new, frozendict({key: tag}), store, fresh)
    assert drawn == [tag]  # the second pass reuses the tag rather than drawing another
    assert second.delta == first.delta
    assert second.diff[key].old is old_realm
    assert second.diff[key].new is new_realm
    assert second.diff[key].provider_tag is tag  # inherited, so the provider owns it
    assert plan_splice(second, store) == (Splice(key=key, old=old_realm, new=new_realm),)


def test_plan_isolation_orders_its_moves_by_key_name() -> None:
    """One reassignment over several keys yields one move per key, in a stable order — `Δ` is
    a `frozenset`, so the alternative is a plan (and a splice tuple) that reads differently
    from one process to the next."""
    host = FakeHost()
    keys = [Key[Any, Any](name) for name in ("c", "a", "b")]
    realms: dict[Key[Any, Any], Realm] = {}
    new: dict[Key[Any, Any], Realm] = {}
    tags: dict[Key[Any, Any], object] = {}
    store: dict[Realm, Impl[Any]] = {}
    for key in keys:
        old_realm = Realm(f"old-{key.name}")
        impl, _provider, provider_ctx = _impl_at(host, key, key.name)
        tag = object()
        provider_ctx.tags[key] = tag
        realms[key], new[key], tags[key], store[old_realm] = old_realm, Realm(f"new-{key.name}"), tag, impl

    live: Store = frozendict(store)
    patch = plan_isolation(frozendict(realms), frozendict(new), frozendict(tags), live, _no_fresh)

    assert patch.delta == frozenset(keys)
    assert [key.name for key in patch.diff] == ["a", "b", "c"]
    assert [splice.key.name for splice in plan_splice(patch, live)] == ["a", "b", "c"]


# --- pure (de)serialization ----------------------------------------------------------------


def test_format_tree_round_trips_through_parse_tree() -> None:
    leaf = Entry(
        id="leaf",
        url="pkg:leaf",
        isolate=frozendict({"db": True, "cache": "shared-cache"}),
        intercept=frozendict({"db": {"pool": 4}}),
        config={"x": 1, "y": [1, 2, 3]},
        disabled=True,
    )
    child = Tree(entries=(leaf,), children=frozendict())
    tree = Tree(entries=(Entry(id="root", url="pkg:root"),), children=frozendict({"child": child}))

    text = format_tree(tree)
    assert isinstance(text, str)
    assert parse_tree(text) == tree


def test_format_tree_round_trips_an_empty_tree() -> None:
    tree = Tree(entries=(), children=frozendict())
    assert parse_tree(format_tree(tree)) == tree


def test_format_tree_round_trips_a_groups_config() -> None:
    """Paper lines 3419-3420: "an `@cordisjs/group` entry's config **is its list of child
    entries**." A bare `json.dumps` cannot serialize an `Entry`, so a tuple of entries nested
    inside `config` must round-trip through `format_tree`/`parse_tree` too, not just through
    `Tree.children` (`group`/`include` themselves are `loader.py`'s, not this module's, but
    the entries they configure with are composition's own values)."""
    child_a = Entry(id="a", url="pkg:a")
    child_b = Entry(id="b", url="pkg:b", disabled=True)
    group_entry = Entry(id="group", url="pkg:group", config=(child_a, child_b))
    tree = Tree(entries=(group_entry,), children=frozendict())

    restored = parse_tree(format_tree(tree))
    assert restored == tree
    assert isinstance(restored.entries[0].config, tuple)
    assert all(isinstance(item, Entry) for item in restored.entries[0].config)


def test_format_tree_round_trips_a_json_config_payload() -> None:
    """The `kind` envelope is what tells a nested entry apart from an object that merely looks
    like one, so a payload of the envelope's own shape survives it."""
    tree = Tree(
        entries=(
            Entry(id="a", url="pkg:a", config={"kind": "entries", "value": [1, 2]}),
            Entry(id="b", url="pkg:b", config=None),
            Entry(id="c", url="pkg:c", config=()),
        ),
        children=frozendict(),
    )
    restored = parse_tree(format_tree(tree))
    assert restored == tree
    assert restored.entries[0].config == {"kind": "entries", "value": [1, 2]}
    assert restored.entries[1].config is None


def test_format_tree_is_stable_and_readable() -> None:
    """Two trees that are equal format identically, whatever order their tables were built in:
    the output is a file a person diffs."""
    one = Tree(
        entries=(Entry(id="e", url="pkg:e", isolate=frozendict({"a": True, "b": "x"})),),
        children=frozendict(),
    )
    other = Tree(
        entries=(Entry(id="e", url="pkg:e", isolate=frozendict({"b": "x", "a": True})),),
        children=frozendict(),
    )
    assert format_tree(one) == format_tree(other)
    assert "\n" in format_tree(one)


def test_format_tree_refuses_a_child_list_it_cannot_round_trip() -> None:
    """A group's child list held as a `list[Entry]` would reach `json.dumps` as an `Entry` and
    raise `TypeError` from inside the standard library; it is refused here with what to write
    instead, since the format round-trips a `tuple[Entry, ...]`."""
    tree = Tree(
        entries=(Entry(id="group", url="pkg:group", config=[Entry(id="a", url="pkg:a")]),),
        children=frozendict(),
    )
    with pytest.raises(ValueError) as excinfo:
        format_tree(tree)
    assert "tuple[Entry, ...]" in str(excinfo.value)
    assert "'group'" in str(excinfo.value)


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ('{"entries": [{"id": "my-entry"}]}', "'url'"),
        ('{"entries": [{"id": "my-entry", "url": 1}]}', "the number 1"),
        ('{"entries": [{"url": "pkg:e"}]}', "'id'"),
        ('{"entries": [{"id": "my-entry", "url": "pkg:e", "urls": "x"}]}', "['urls']"),
        ('{"entries": [{"id": "my-entry", "url": "pkg:e", "isolate": {"db": 3}}]}', "isolate['db']"),
        ('{"entries": [{"id": "my-entry", "url": "pkg:e", "isolate": 3}]}', "'isolate'"),
        ('{"entries": [{"id": "my-entry", "url": "pkg:e", "disabled": "yes"}]}', "true or false"),
        ('{"entries": [{"id": "my-entry", "url": "pkg:e", "config": {"value": 1}}]}', "envelope"),
        (
            '{"entries": [{"id": "my-entry", "url": "pkg:e", "config": {"kind": "entries", "value": 1}}]}',
            "list",
        ),
        ('{"entries": {}}', "JSON list"),
        ('{"trees": []}', "['trees']"),
        ("[]", "JSON object"),
    ],
)
def test_parse_tree_refuses_what_it_cannot_read(text: str, fragment: str) -> None:
    """A field this format cannot read is refused, naming the entry and saying what to write —
    never dropped. A silently ignored `config` or a silently ignored `isolate` value would
    configure a fiber nobody asked for, which is the failure `UnknownKey` exists to prevent one
    layer further in."""
    with pytest.raises(ValueError) as excinfo:
        parse_tree(text)
    assert fragment in str(excinfo.value)


def test_parse_tree_names_the_entry_it_refused() -> None:
    with pytest.raises(ValueError) as excinfo:
        parse_tree('{"entries": [{"id": "my-entry", "url": "pkg:e", "isolate": {"db": 3}}]}')
    assert "my-entry" in str(excinfo.value)


def test_parse_tree_rejects_malformed_text() -> None:
    with pytest.raises(ValueError):
        parse_tree("not json at all")


def test_parse_tree_is_tree_from_data_over_json_loads() -> None:
    """One reader for both routes: `parse_tree` is the text half, `tree_from_data` the data half.

    `tree_from_data` is public for `loader.include`, whose payload may carry a parser of its own
    (§5.2.1's YAML, which cordis does not vendor), so that parser's result reaches this reader
    without a `json.dumps` round trip.
    """
    text = format_tree(
        Tree(
            entries=(Entry(id="e", url="pkg:e", isolate=frozendict({"db": True})),),
            children=frozendict(
                {"nested": Tree(entries=(Entry(id="n", url="pkg:n"),), children=frozendict())}
            ),
        )
    )

    assert tree_from_data(json.loads(text)) == parse_tree(text)


def test_tree_from_data_reads_a_payload_json_cannot_round_trip() -> None:
    """`Entry.config` is `Any` (Definition 81), and this is the half that can honour that.

    An injected parser for a richer format returns Python objects JSON has no spelling for, so
    `tree_from_data` keeps the value it was handed; reaching this reader through `json.dumps`
    instead refused it with the serializer's own `TypeError`.
    """
    payload = {1: object()}  # neither key nor value survives `json.dumps`

    read = tree_from_data(
        {"entries": [{"id": "e", "url": "pkg:e", "config": {"kind": "json", "value": payload}}]}
    )

    assert read.entries[0].config is payload
    with pytest.raises(TypeError):  # the route this replaced, shown to be the barrier
        json.dumps(payload)


def test_tree_from_data_refuses_a_field_with_its_own_message() -> None:
    """The field checks are this reader's, so both routes refuse identically (`..._refuses_*`)."""
    with pytest.raises(ValueError) as excinfo:
        tree_from_data({"entries": [{"id": "my-entry", "url": "pkg:e", "isolate": {"db": 3}}]})
    assert "my-entry" in str(excinfo.value)
