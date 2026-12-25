"""Definitions 53/54 and Algorithms 3/5/6's decisions in isolation: `target_view` (⊥ by sentinel,
never by truthiness - R-D; no `failed` parameter - R-H), `digest`'s uid projection, `quiet`'s
outcome clause, `relied` against `relied_coarse`, `provided`'s dynamic reading (OD-15),
`plan_insert` at `(k, r)` pairs, `candidates` with `realm_test`, the three `decide_*` branch
tables (a recovery failure does not withhold re-entry) and `resolve_access`'s two errors.

Three claims here are contracts on the *shell* rather than on a printed line, pinned where the
decision lives: two keys mapped onto one realm share one binding, so the resolution compares no
record's key against the declared one (Definition 24); `plan_insert` has no `m ≠ n` conjunct, so
§2.4's post-insertion re-check must filter the inserting fiber's own `Claim`; and `relied` reads
eq. 50's `k ∈ d_m`, so a `Reliance`'s `inject` and `committed` must be projected off one fiber at
one moment.

Unit tests: every function in `cordis.decisions` is pure, so there is no runtime and no task
here. `conftest`'s fakes appear only as *value builders* - a `FakeFiber` is what gives an `Impl`
a `fiber.uid` to project and a `Candidate` a uid to return, and nothing in this file asserts on
a fake's own behaviour.

The toy keys come from `conftest` and are never re-minted locally: `Key` equality is by `name`
while `own_realm` is drawn per *object* (§1.2), so a local `Key("db")` would compare equal to
`conftest.DB` and still resolve to a second store slot, which is exactly the confusion these
tests are supposed to detect in `decisions`.
"""

import random
from typing import Any

import pytest
from libs.cordis.tests.conftest import BUS, CACHE, DB, LOG, PORT, FakeContext, FakeFiber, FakeHost

from cordis import (
    Candidate,
    FiberState,
    Impl,
    Key,
    NoTarget,
    NotifyTest,
    ProvisionConflict,
    Realm,
    Store,
    Target,
    View,
)
from cordis.coeffects import realm_of
from cordis.decisions import (
    Claim,
    Frame,
    Quiescence,
    Reliance,
    binding_test,
    candidates,
    decide_refresh,
    decide_reload_exit,
    decide_unload_exit,
    digest,
    plan_insert,
    provided,
    quiet,
    realm_test,
    relied,
    relied_coarse,
    resolve,
    resolve_access,
    target_view,
)
from cordis.errors import InactiveAccess, UndeclaredAccess

# --- value builders --------------------------------------------------------------------------


def _row(
    host: FakeHost,
    /,
    *,
    provide: tuple[Key[Any, Any], ...] = (),
    inject: tuple[Key[Any, Any], ...] = (),
    state: FiberState = FiberState.ACTIVE,
    name: str = "row",
) -> FakeFiber:
    """A registered fiber with its own derived context, for the `Impl`s it will hold.

    `FakeFiber.ctx` raises unless `own_ctx` is set, which is Algorithm 4 Line 8 skipped; the
    `Impl` record names the context the `set` was issued on (R-C), so a provider needs one.
    """
    fiber = FakeFiber(
        uid=host.fresh_uid(),
        provide=frozenset(provide),
        inject=frozendict({key: None for key in inject}),
        state=state,
        name=name,
    )
    ctx = FakeContext(host, fiber)
    fiber.own_ctx = ctx
    fiber.own_parent = ctx
    host.registry[fiber.uid] = fiber
    return fiber


def _impl(key: Key[Any, Any], value: Any, fiber: FakeFiber, /) -> Impl[Any]:
    """An `Impl` as `ctx.set`'s callback builds one."""
    return Impl(key, value, fiber, fiber.ctx)


def _store(*bindings: tuple[Realm, Impl[Any]]) -> Store:
    """`σ`, keyed by realm alone (Definition 24)."""
    return frozendict(dict(bindings))


def _view(*bindings: tuple[Key[Any, Any], Impl[Any]]) -> View:
    """`ω`, a key-keyed map of the store's own records."""
    return frozendict(dict(bindings))


def _reliance(
    fiber: FakeFiber,
    /,
    *,
    installed: bool,
    committed: View | None = None,
    inject: tuple[Key[Any, Any], ...] = (),
    realms: dict[Key[Any, Any], Realm] | None = None,
) -> Reliance:
    """One registry row as both readings of Definition 54 see it."""
    return Reliance(
        uid=fiber.uid,
        installed=installed,
        committed=committed,
        inject=frozenset(inject),
        realms=frozendict(realms or {}),
    )


def _candidate(
    uid: int,
    /,
    *,
    inject: tuple[Key[Any, Any], ...] = (),
    realms: dict[Key[Any, Any], Realm] | None = None,
) -> Candidate:
    """One registry row as Algorithm 3 Line 5 sees it."""
    return Candidate(
        uid=uid,
        inject=frozendict({key: None for key in inject}),
        realms=frozendict(realms or {}),
        tags=frozendict(),
    )


# --- Definition 53: the target view ---------------------------------------------------------


def test_target_view() -> None:
    """Def 53 / eq. 48, and R-H: ⊥ on retirement or an unresolved key, and nothing else.

    The ACTIVE filter is eq. 46's and is the reason `active` is a parameter: a binding still
    sitting in the store under a fiber that has entered UNLOADING resolves no declaration
    (paper lines 1904-1907 - that is what keeps L-Unload's guard from deadlocking).
    """
    host = FakeHost()
    provider = _row(host, provide=(DB, CACHE))
    db, cache = _impl(DB, "dsn", provider), _impl(CACHE, "redis", provider)
    store = _store((DB.own_realm, db), (CACHE.own_realm, cache))
    live = frozenset({provider.uid})

    resolved = target_view(
        retired=False, inject=frozenset({DB, CACHE}), realms=frozendict(), store=store, active=live
    )
    assert resolved == frozendict({DB: provider.uid, CACHE: provider.uid})

    # τ_n alone takes it to ⊥, with the same resolvable environment.
    assert (
        target_view(
            retired=True,
            inject=frozenset({DB, CACHE}),
            realms=frozendict(),
            store=store,
            active=live,
        )
        is NoTarget
    )

    # A key with no binding at its realm.
    assert (
        target_view(retired=False, inject=frozenset({DB, LOG}), realms=frozendict(), store=store, active=live)
        is NoTarget
    )

    # A binding whose installing fiber is not ACTIVE: present in the store, absent from σ_γ.
    assert (
        target_view(
            retired=False,
            inject=frozenset({DB}),
            realms=frozendict(),
            store=store,
            active=frozenset(),
        )
        is NoTarget
    )


def test_target_view_resolves_each_key_at_its_own_realm() -> None:
    """Definition 24 inside Definition 53: `ρ(k)` decides which slot a declaration reads.

    A declarer isolated to a realm nothing is bound in is unsatisfied although the shared
    realm holds a binding, and satisfied once a provider binds in *that* realm - which is
    §4.4 Isolation's "two fibers providing one key in different realms provide different
    pairs" read from the consumer's side.
    """
    host = FakeHost()
    shared = _row(host, provide=(DB,), name="shared")
    local = _row(host, provide=(DB,), name="local")
    own_realm = Realm("local-db")
    store = _store((DB.own_realm, _impl(DB, "shared", shared)))
    isolated = frozendict({DB: own_realm})
    live = frozenset({shared.uid, local.uid})

    assert (
        target_view(retired=False, inject=frozenset({DB}), realms=isolated, store=store, active=live)
        is NoTarget
    )

    moved = _store((DB.own_realm, _impl(DB, "shared", shared)), (own_realm, _impl(DB, "local", local)))
    assert target_view(
        retired=False, inject=frozenset({DB}), realms=isolated, store=moved, active=live
    ) == frozendict({DB: local.uid})
    # The notifier's own, un-isolated resolution is untouched by the isolated one.
    assert target_view(
        retired=False, inject=frozenset({DB}), realms=frozendict(), store=moved, active=live
    ) == frozendict({DB: shared.uid})


def test_two_keys_in_one_realm_share_one_binding() -> None:
    """Definition 24 / paper line 1082: the realm *is* the slot, so `ρ` is the whole lookup.

    A declaration of `DB` isolated into `CACHE`'s realm resolves to the record sitting there -
    `CACHE`'s - because two keys mapped onto one realm share one binding, which is Definition
    24's mechanism and the reason the store is keyed by realm alone (§1.2b). So the resolution
    deliberately does **not** compare the record's own key against the declared one: an
    implementation that did would make a shared realm unable to share anything, and would
    report the declaration unresolved against a store slot that is bound.
    """
    host = FakeHost()
    provider = _row(host, provide=(CACHE,))
    cached = _impl(CACHE, "redis", provider)
    store = _store((CACHE.own_realm, cached))
    live = frozenset({provider.uid})
    shared = frozendict({DB: CACHE.own_realm})

    assert target_view(
        retired=False, inject=frozenset({DB}), realms=shared, store=store, active=live
    ) == frozendict({DB: provider.uid})
    view = resolve(inject=frozendict({DB: None}), realms=shared, store=store, active=live)
    assert view is not None
    assert view[DB] is cached


def test_empty_inject_is_not_bottom() -> None:
    """R-D: `inject = {}` gives a real, **falsy** target, and ⊥ is a sentinel.

    The common case - a component with no dependencies - is exactly the one a truthiness test
    breaks, so the assertions below are deliberately about a falsy value that is not ⊥, and
    about the two comparing unequal in both directions.
    """
    empty = target_view(
        retired=False, inject=frozenset(), realms=frozendict(), store=_store(), active=frozenset()
    )
    assert empty is not NoTarget
    assert empty == frozendict()
    assert not empty  # falsy, and still a target

    # Through `object` because mypy rejects the comparison as non-overlapping - which is the
    # static half of the same claim; the assertion is the runtime half, and both are wanted.
    bottom: object = NoTarget
    falsy_target: object = frozendict()
    assert falsy_target != bottom
    assert bottom != falsy_target

    # So moving between the two is a real change Algorithm 5 Line 3 lets through.
    assert (
        decide_refresh(target=empty, recorded=NoTarget, in_flight=False, failed=False, installed=False)
        == "load"
    )
    assert (
        decide_refresh(target=NoTarget, recorded=empty, in_flight=False, failed=False, installed=True)
        == "unload"
    )


# --- the uid projection and the resolution --------------------------------------------------


def test_digest_is_the_uid_projection() -> None:
    """R-C: the digest records the *provider*, not the value and not the record's identity.

    Both halves of lines 3273-3279 at once: a replacement provider binding an equal value
    changes the digest (so the dependent reloads), while the same provider rebinding a new
    value does not (so a self-overwrite is not observed).
    """
    host = FakeHost()
    first, second = _row(host, provide=(DB,), name="first"), _row(host, provide=(DB,), name="second")

    assert digest(_view((DB, _impl(DB, "dsn", first)))) == frozendict({DB: first.uid})
    # A different fiber providing an equal value does not compare equal.
    assert digest(_view((DB, _impl(DB, "dsn", second)))) != digest(_view((DB, _impl(DB, "dsn", first))))
    # The same fiber providing a different value does.
    assert digest(_view((DB, _impl(DB, "moved", first)))) == digest(_view((DB, _impl(DB, "dsn", first))))
    assert digest(frozendict()) == frozendict()


def test_resolve_returns_the_stores_own_records() -> None:
    """Algorithm 5 Line 14's `resolve(inject)`: the store's `Impl`s by reference, or `None`.

    Identity is the claim (R-C): a dependent's `fiber.committed[k]` and the store slot must be
    the *same* record, which is what makes a provider's later mutation readable through the
    view (paper lines 1829-1830) rather than a copy taken at commit time.
    """
    host = FakeHost()
    provider = _row(host, provide=(DB,))
    db = _impl(DB, "dsn", provider)
    store = _store((DB.own_realm, db))
    live = frozenset({provider.uid})

    view = resolve(inject=frozendict({DB: None}), realms=frozendict(), store=store, active=live)
    assert view is not None
    assert view[DB] is db

    assert (
        resolve(
            inject=frozendict({DB: None, LOG: None}),
            realms=frozendict(),
            store=store,
            active=live,
        )
        is None
    )
    assert (
        resolve(inject=frozendict({DB: None}), realms=frozendict(), store=store, active=frozenset()) is None
    )
    # The degenerate component resolves to an empty view, never to "unresolved".
    assert (
        resolve(inject=frozendict(), realms=frozendict(), store=_store(), active=frozenset()) == frozendict()
    )


def test_resolve_and_target_view_agree() -> None:
    """The coherence Algorithm 5 Lines 13-14 rest on: one resolution, two projections.

    `reload` resolves and then compares `target_view` against the target `divert` decided on,
    in one await-free block. If the two disagreed about the ACTIVE filter or about `ρ`, a
    `resolve` of `None` could meet a non-⊥ target (or the reverse) and the fiber would run
    `apply` against an unsatisfied environment - the window §2.5 spends three paragraphs
    closing. Asserted here over every shape of environment the two see.
    """
    host = FakeHost()
    provider = _row(host, provide=(DB, CACHE))
    stale = _row(host, provide=(LOG,), state=FiberState.UNLOADING, name="stale")
    store = _store(
        (DB.own_realm, _impl(DB, "dsn", provider)),
        (CACHE.own_realm, _impl(CACHE, "redis", provider)),
        (LOG.own_realm, _impl(LOG, [], stale)),
    )
    live = frozenset({provider.uid})
    elsewhere = Realm("elsewhere")

    for declared, realms in (
        ((), frozendict()),
        ((DB,), frozendict()),
        ((DB, CACHE), frozendict()),
        ((DB, LOG), frozendict()),
        ((LOG,), frozendict()),
        ((BUS,), frozendict()),
        ((DB,), frozendict({DB: elsewhere})),
    ):
        inject = frozendict({key: None for key in declared})
        view = resolve(inject=inject, realms=realms, store=store, active=live)
        target = target_view(retired=False, inject=inject.keys(), realms=realms, store=store, active=live)
        assert (view is None) == (target is NoTarget), declared
        if view is not None:
            assert digest(view) == target, declared


# --- eq. 49: quiescence ----------------------------------------------------------------------


def _quiescence(
    uid: int,
    state: FiberState,
    /,
    *,
    has_outcome: bool = False,
    target: Target | NoTarget = NoTarget,
    committed: Target | NoTarget = NoTarget,
) -> Quiescence:
    return Quiescence(uid=uid, state=state, has_outcome=has_outcome, target=target, committed=committed)


def test_quiet_admits_failed() -> None:
    """Eq. 49 plus §4.4: a fiber carrying an outcome is quiet whatever its target view.

    Keyed on the outcome and not on a state tag (R-G): there is no FAILED member of
    `FiberState`, the row below is INACTIVE, and the only difference between the quiet case
    and the restless one is `has_outcome`. Without the amendment the state would never be
    quiet again, because `decide_refresh` answers `"record"` for a failed fiber for ever (the
    test below) while `target_view` keeps recomputing a non-⊥ target (R-H).
    """
    live_target = frozendict({DB: 7})
    failed = _quiescence(1, FiberState.INACTIVE, has_outcome=True, target=live_target)
    healthy = _quiescence(1, FiberState.INACTIVE, has_outcome=False, target=live_target)

    assert quiet([failed])
    assert not quiet([healthy])
    # And it is the outcome alone that excuses the ⊥ clause: with a ⊥ target either is quiet.
    assert quiet([_quiescence(1, FiberState.INACTIVE, has_outcome=False, target=NoTarget)])


def test_quiet_requires_every_fiber_settled() -> None:
    """Eq. 49's three clauses: ⊥ when INACTIVE, `target = ω` when ACTIVE, false otherwise.

    The third clause is "no transition left in progress" (paper line 1810), and an outcome does
    not excuse it: a fiber mid-transition is not settled, and `quiet` must agree with
    `settle()`'s transition count by construction (§1.10c).
    """
    view = frozendict({DB: 7})
    assert quiet([_quiescence(1, FiberState.ACTIVE, target=view, committed=view)])
    assert not quiet([_quiescence(1, FiberState.ACTIVE, target=frozendict({DB: 8}), committed=view)])
    assert not quiet([_quiescence(1, FiberState.ACTIVE, target=NoTarget, committed=view)])

    for transitioning in (FiberState.LOADING, FiberState.UNLOADING):
        assert not quiet([_quiescence(1, transitioning, target=view, committed=view)])
        assert not quiet([_quiescence(1, transitioning, has_outcome=True, target=NoTarget)])

    # The amendment relaxes the INACTIVE line and only that line, which matters most on the one
    # other line a carried outcome is reachable at: a `"recovery"` failure does not withhold
    # re-entry (§1.7 `Origin`), so `decide_unload_exit` chains back into reload and the fiber
    # arrives ACTIVE still carrying the error - and is then held to `target = ω` like any other.
    assert not quiet(
        [_quiescence(1, FiberState.ACTIVE, has_outcome=True, target=frozendict({DB: 8}), committed=view)]
    )
    assert quiet([_quiescence(1, FiberState.ACTIVE, has_outcome=True, target=view, committed=view)])

    # Every fiber, not some: one restless row is enough.
    assert not quiet(
        [
            _quiescence(1, FiberState.ACTIVE, target=view, committed=view),
            _quiescence(2, FiberState.LOADING, target=view, committed=view),
        ]
    )
    assert quiet([])


# --- Definition 54: the guard ----------------------------------------------------------------


def test_relied_reads_committed_not_target() -> None:
    """Def 54 / eq. 50: "`relied_n(γ)` tests whether some **committed view** names `n`".

    Five rows, each isolating one conjunct of eq. 50: the committed view is what is read (a
    row whose view names the provider counts even with nothing else pointing at it),
    `installed_m` is required (a stale view on an INACTIVE row counts for nothing), `m ≠ n` (a
    fiber reading its own provision does not keep itself alive), `k ∈ d_m` (a binding sitting
    in a view at a key the row does not declare is outside the quantifier), and a row that
    *declares* the key while holding no view does not count - which is the case a
    target-reading implementation gets wrong, since that row's target names the provider while
    its `ω` does not.
    """
    host = FakeHost()
    provider = _row(host, provide=(DB,), name="provider")
    db = _impl(DB, "dsn", provider)
    naming = _view((DB, db))

    # The view names the provider at a declared key, and nothing else about the row does.
    assert relied(provider.uid, [_reliance(_row(host), installed=True, committed=naming, inject=(DB,))])
    # ¬installed_m: the view is stale, the row contributes no disjunct (Lemma 62's reading).
    assert not relied(provider.uid, [_reliance(_row(host), installed=False, committed=naming, inject=(DB,))])
    # m ≠ n.
    assert not relied(provider.uid, [_reliance(provider, installed=True, committed=naming, inject=(DB,))])
    # `k ∈ d_m`: eq. 50 quantifies over the row's declared keys, so a view holding a binding at
    # a key outside `d_m` is read at no `k` at all. `ω_m` is total on `d_m` and valued nowhere
    # else (Definition 63 clause 3), so the two readings coincide in every well-formed state -
    # which is exactly why `registry` must project `inject` and `committed` off one fiber at one
    # moment, an under-filled `inject` turning L-Unload's guard off rather than on.
    assert not relied(provider.uid, [_reliance(_row(host), installed=True, committed=naming, inject=())])
    assert relied(provider.uid, [_reliance(_row(host), installed=True, committed=naming, inject=(DB, CACHE))])
    # Declared and resolvable, but nothing committed: L-Unload is not held back by it.
    consumer = _row(host, inject=(DB,), state=FiberState.LOADING)
    declaring = _reliance(consumer, installed=True, committed=None, inject=(DB,))
    assert not relied(provider.uid, [declaring])
    assert not relied(provider.uid, [_reliance(consumer, installed=True, committed=_view())])
    # The coarser reading disagrees on exactly that row, which is the point of having both.
    assert relied_coarse(provider.uid, frozenset({DB}), frozendict(), [declaring])


def test_relied_ignores_a_declarer_in_another_realm() -> None:
    """Paper lines 1900-1901: "neither is one that resolved a key of `n`'s in another realm".

    Both readings must drop such a row, and for different reasons - `relied` because that
    row's committed view names whoever provides the key *there*, and `relied_coarse` because
    the pair `(k, ρ_m(k))` is none of `n`'s - which is why the coarser reading needs the
    realms at all. The conjunct is what keeps Line 25's drain from waiting on a dependent that
    reads the key somewhere else (paper lines 3292-3294).
    """
    host = FakeHost()
    here = _row(host, provide=(DB,), name="here")
    there = _row(host, provide=(DB,), name="there")
    elsewhere = Realm("elsewhere")
    consumer = _row(host, inject=(DB,), name="consumer")
    row = _reliance(
        consumer,
        installed=True,
        committed=_view((DB, _impl(DB, "other", there))),
        inject=(DB,),
        realms={DB: elsewhere},
    )

    assert not relied(here.uid, [row])
    assert not relied_coarse(here.uid, frozenset({DB}), frozendict(), [row])
    # The provider in the realm the consumer actually resolved at *is* relied upon by it.
    assert relied(there.uid, [row])
    assert relied_coarse(there.uid, frozenset({DB}), frozendict({DB: elsewhere}), [row])
    # And a row declaring none of `n`'s keys is no obstacle under either reading.
    stranger = _reliance(
        _row(host, inject=(LOG,), name="stranger"),
        installed=True,
        committed=_view((LOG, _impl(LOG, [], _row(host, provide=(LOG,), name="logs")))),
        inject=(LOG,),
    )
    assert not relied(here.uid, [stranger])
    assert not relied_coarse(here.uid, frozenset({DB}), frozendict(), [stranger])


def _random_registry(
    rng: random.Random, host: FakeHost, /
) -> tuple[list[Reliance], dict[int, tuple[frozenset[Key[Any, Any]], Any]]]:
    """A registry obeying O-Insert's single-source discipline, built provision-first.

    Lines 1902-1903 state the coincidence of the two readings *under* that discipline, so the
    generator has to honour it rather than randomize the views independently: each `(k, r)`
    pair gets at most one provider, and an installed row's committed view is then the one
    resolution its declarations admit (`ω_m` total on `d_m`, Definition 63 clause 3). A
    generator that scattered views freely would break the hypothesis, and the test would fail
    for a reason that is not the theorem.
    """
    keys = (DB, CACHE, LOG)
    pool = (DB.own_realm, CACHE.own_realm, LOG.own_realm, Realm("shared-a"), Realm("shared-b"))
    owner: dict[tuple[Key[Any, Any], Realm], FakeFiber] = {}
    plan: list[tuple[FakeFiber, frozenset[Key[Any, Any]], Any, frozenset[Key[Any, Any]]]] = []

    for _ in range(rng.randint(1, 4)):
        realms = frozendict(
            {key: rng.choice(pool) for key in keys if rng.random() < 0.5}  # ρ, partial
        )
        declared = frozenset(key for key in keys if rng.random() < 0.6)
        claimed: set[Key[Any, Any]] = set()
        for key in keys:
            pair = (key, realm_of(realms, key))
            if rng.random() < 0.5 and pair not in owner:
                claimed.add(key)
        fiber = _row(host, provide=tuple(claimed), inject=tuple(declared))
        for key in claimed:
            owner[(key, realm_of(realms, key))] = fiber
        plan.append((fiber, frozenset(claimed), realms, declared))

    rows: list[Reliance] = []
    index: dict[int, tuple[frozenset[Key[Any, Any]], Any]] = {}
    for fiber, claims, realm_table, declarations in plan:
        resolved: dict[Key[Any, Any], FakeFiber] = {}
        unresolved = False
        for key in declarations:
            provider = owner.get((key, realm_of(realm_table, key)))
            if provider is None:
                unresolved = True
            else:
                resolved[key] = provider
        installed = not unresolved and rng.random() < 0.7
        committed = (
            _view(*((key, _impl(key, "v", provider)) for key, provider in resolved.items()))
            if installed
            else None
        )
        rows.append(
            Reliance(
                uid=fiber.uid,
                installed=installed,
                committed=committed,
                inject=declarations,
                realms=realm_table,
            )
        )
        index[fiber.uid] = (claims, realm_table)
    return rows, index


def test_relied_coarse_agrees() -> None:
    """Lines 1902-1903: the per-binding and the per-fiber readings coincide under O-Insert.

    Checked over 400 seeded random registries that honour the single-source discipline the
    coincidence is stated under. The corpus is asserted to be non-degenerate first - both
    answers must occur, and both functions must sometimes say `True` - because an agreement
    over registries where nothing is ever relied upon is an agreement about nothing.
    """
    rng = random.Random(20261118)
    seen: set[bool] = set()
    checked = 0

    for _ in range(400):
        host = FakeHost()
        rows, index = _random_registry(rng, host)
        for uid, (provide, realms) in index.items():
            fine = relied(uid, rows)
            coarse = relied_coarse(uid, provide, realms, rows)
            assert fine == coarse, (uid, rows)
            seen.add(fine)
            checked += 1

    assert checked > 400, checked
    assert seen == {True, False}, seen


# --- O-Insert's last premise ------------------------------------------------------------------


def test_plan_insert_ignores_lifecycle_state() -> None:
    """O-Insert's `∀m ∈ dom(F_γ). p ∩ p_m = ∅` quantifies over the whole registry (line 1747).

    `Claim` carries no lifecycle field at all, which is the design's way of making that
    unconditional: an INACTIVE or UNLOADING fiber's provision claim still refuses an insertion,
    which is why Lemma 62(2) excepts "an O-Insert claiming a key of `p_n`" and why `remove`
    exists (§1.10c). The rows below are built from fibers in exactly those states.
    """
    host = FakeHost()
    for state in (FiberState.INACTIVE, FiberState.UNLOADING, FiberState.LOADING, FiberState.ACTIVE):
        holder = _row(host, provide=(DB,), state=state, name=f"holder-{state}")
        rows = [Claim(uid=holder.uid, provide=frozenset({DB}), realms=frozendict())]
        conflict = plan_insert(frozenset({DB}), frozendict(), rows)
        assert isinstance(conflict, ProvisionConflict), state
        assert conflict.key is DB
        assert conflict.holder == holder.uid
        assert conflict.realm is DB.own_realm

    # A disjoint provision, and an empty registry, both pass.
    rows = [Claim(uid=1, provide=frozenset({DB}), realms=frozendict())]
    assert plan_insert(frozenset({CACHE}), frozendict(), rows) is None
    assert plan_insert(frozenset({DB}), frozendict(), []) is None


def test_plan_insert_is_read_at_key_realm_pairs() -> None:
    """§4.4 Isolation (line 2927): disjointness **within a realm**, not outright.

    "Two fibers providing one key in different realms provide different pairs", so one key is
    providable twice as long as the realms differ - and the refusal returns rather than raises,
    because where it surfaces is the shell's decision (§2.4).
    """
    local = Realm("local")
    holder = Claim(uid=3, provide=frozenset({DB}), realms=frozendict({DB: local}))

    assert plan_insert(frozenset({DB}), frozendict(), [holder]) is None
    assert plan_insert(frozenset({DB}), frozendict({DB: Realm("other")}), [holder]) is None

    clash = plan_insert(frozenset({DB}), frozendict({DB: local}), [holder])
    assert isinstance(clash, ProvisionConflict)
    assert clash.realm is local
    # Returned, never raised: the premise is a decision, and `None` is "insertable".
    assert isinstance(plan_insert(frozenset({DB}), frozendict({DB: local}), [holder]), Exception)


def test_plan_insert_has_no_self_conjunct() -> None:
    """O-Insert's premise is read over `dom(F_γ)`, which the claimant is not yet a member of.

    `plan_insert` carries no `m ≠ n` conjunct and cannot: `Claim` is a projection of a
    *registry* row and the eager check (§2.4) runs before the fiber has a row or a uid, so
    every row handed in is another fiber's. A row carrying the claimant's own provision is
    therefore a conflict with itself - harmless at the eager check and a trap at §2.4's
    post-insertion re-check, which must filter the inserting fiber's own `Claim` out. Pinned
    here because the fix is `registry.py`'s and this is the contract it has to honour.
    """
    claimant = Claim(uid=11, provide=frozenset({DB}), realms=frozendict())
    other = Claim(uid=12, provide=frozenset({CACHE}), realms=frozendict())

    conflict = plan_insert(frozenset({DB}), frozendict(), [claimant, other])
    assert isinstance(conflict, ProvisionConflict)
    assert conflict.holder == claimant.uid
    # With that one row filtered out, as the re-check must, the registry admits the insertion.
    assert plan_insert(frozenset({DB}), frozendict(), [other]) is None


# --- Algorithm 5's `provided` ------------------------------------------------------------------


def test_provided_is_dynamic() -> None:
    """Alg 5 L19/L25: `provided` is `dom(σ_n)`, the keys this fiber **installed**.

    A conditional provision is legal (paper line 3396), so a fiber may declare two keys in
    `p_n` and install one; the static reading would then drain on a key nothing ever bound
    (OD-15). The keys come off the records, not off the realms, so a key isolated away from its
    own realm is still reported under its own name.
    """
    host = FakeHost()
    conditional = _row(host, provide=(DB, CACHE), name="conditional")
    other = _row(host, provide=(LOG,), name="other")
    elsewhere = Realm("elsewhere")
    store = _store(
        (DB.own_realm, _impl(DB, "dsn", conditional)),
        (elsewhere, _impl(BUS, "bus", conditional)),
        (LOG.own_realm, _impl(LOG, [], other)),
    )

    assert provided(store, conditional.uid) == frozenset({DB, BUS})
    assert provided(store, other.uid) == frozenset({LOG})
    assert provided(store, 999) == frozenset()
    assert provided(_store(), conditional.uid) == frozenset()


# --- Algorithm 3's filter ----------------------------------------------------------------------


def test_candidates() -> None:
    """Alg 3 Lines 2-9: the declaration conjunct is `candidates`' own, and `test` is required.

    Line 5 is a conjunction, and the membership half is applied here so that nothing a caller
    passes can drop it - asserted with a `test` that accepts everything, against which a
    non-declaring row must still be excluded. Line 8's `break` is the result being a *set* of
    uids: one refresh per fiber per round however many of the notified keys it declares.
    """
    anything: NotifyTest = lambda candidate, key: True  # noqa: E731 - the permissive `test`
    declarer = _candidate(1, inject=(DB, CACHE))
    stranger = _candidate(2, inject=(LOG,))
    rows = [declarer, stranger]

    assert candidates(frozenset({DB}), rows, anything) == frozenset({1})
    # Both notified keys are declared by one fiber: one entry, not two.
    assert candidates(frozenset({DB, CACHE}), rows, anything) == frozenset({1})
    assert candidates(frozenset({LOG}), rows, anything) == frozenset({2})
    assert candidates(frozenset({BUS}), rows, anything) == frozenset()
    assert candidates(frozenset(), rows, anything) == frozenset()

    # The second conjunct refuses what the first admits.
    assert candidates(frozenset({DB}), rows, lambda candidate, key: False) == frozenset()

    # Line 5 pairs the two conjuncts **per key**: a `test` that accepts only a key this row
    # does not declare admits nothing. Evaluating the two halves over the notified keys
    # independently - `any(declared) and any(accepted)` - would admit it, which is the one
    # mis-reading of the conjunction that the cases above cannot tell apart.
    only_log: NotifyTest = lambda candidate, key: key == LOG  # noqa: E731
    assert candidates(frozenset({DB, LOG}), [declarer], only_log) == frozenset()
    assert candidates(frozenset({DB, LOG}), [declarer], anything) == frozenset({1})
    assert candidates(frozenset({DB, LOG}), [stranger], only_log) == frozenset({2})

    # `test` has no default: Algorithm 3's own test needs the notifier, which no NotifyTest sees.
    with pytest.raises(TypeError):
        candidates(frozenset({DB}), rows)  # type: ignore[call-arg]


def test_realm_test_reads_the_notifier() -> None:
    """Alg 3 Line 5's realm half: the candidate's `ρ(k)` against the **notifying** context's.

    Both directions, because a one-sided test passes for a closure that ignores one of the two
    tables: a candidate that isolates the key is dropped by a notifier that does not, and a
    candidate at the key's own realm is dropped by a notifier that isolates it. The conjunct is
    what keeps Line 25's drain from waiting on a dependent resolving the key elsewhere (lines
    3292-3294), and `key in cand.inject` is deliberately **not** here, which is what makes this
    interchangeable with `composition.affected` at `candidates`' `test` parameter.
    """
    local = Realm("local")
    shared_notifier = realm_test(frozendict())
    local_notifier = realm_test(frozendict({DB: local}))
    at_own_realm = _candidate(1, inject=(DB,))
    isolated = _candidate(2, inject=(DB,), realms={DB: local})
    rows = [at_own_realm, isolated]

    assert shared_notifier(at_own_realm, DB)
    assert not shared_notifier(isolated, DB)
    assert local_notifier(isolated, DB)
    assert not local_notifier(at_own_realm, DB)

    # And it drops exactly that fiber when `candidates` applies it.
    assert candidates(frozenset({DB}), rows, shared_notifier) == frozenset({1})
    assert candidates(frozenset({DB}), rows, local_notifier) == frozenset({2})

    # A key neither side isolates resolves to its own realm on both sides (Definition 24).
    assert shared_notifier(_candidate(3, inject=(PORT,)), PORT)
    assert local_notifier(_candidate(3, inject=(PORT,)), PORT)


def test_binding_test_reads_the_realms_the_provider_provides_at() -> None:
    """§10.1: Lines 19 and 25's realm half, read at the provider's **own bindings**.

    Line 5's realm test is stated in the prose as "its declared key resolves to the same realm
    symbol as the provider's" (paper line 3293), and at Lines 19 and 25 the notifier *is* the
    provider: a provision it installed through a derived context (`ctx.isolate(k, r).set(k, v)`)
    is reachable at `r` and not at whatever its own table resolves, so `realm_test(fiber.ctx…)`
    dropped exactly the dependents holding it.

    Two realms for one key is the reachable case `held`'s value is a set for: one fiber may
    `set` one key through two derived contexts, and both sets of dependents are its own.
    """
    local, other = Realm("local"), Realm("other")
    at_own_realm = _candidate(1, inject=(DB,))
    at_local = _candidate(2, inject=(DB,), realms={DB: local})
    at_other = _candidate(3, inject=(DB,), realms={DB: other})
    rows = [at_own_realm, at_local, at_other]

    installed_at_local = binding_test({DB: frozenset({local})})
    assert installed_at_local(at_local, DB)
    assert not installed_at_local(at_own_realm, DB)  # the provider does not provide it there
    assert not installed_at_local(at_other, DB)
    assert candidates(frozenset({DB}), rows, installed_at_local) == frozenset({2})

    installed_twice = binding_test({DB: frozenset({local, other})})
    assert candidates(frozenset({DB}), rows, installed_twice) == frozenset({2, 3})

    # A key the fiber installed nothing of admits nobody, which is what keeps the test's
    # answer the same as `provided`'s key set: Lines 19 and 25 notify about that set alone.
    assert not binding_test({})(at_local, DB)
    assert candidates(frozenset({DB}), rows, binding_test({})) == frozenset()


# --- Algorithm 5's three branch tables ---------------------------------------------------------


def test_decide_refresh_branch_table() -> None:
    """Alg 5 Lines 2-11: `"none"`, `"record"`, `"load"`, `"unload"`.

    Line 3's idempotence first (which is what lets `notify` hand `refresh` the whole registry,
    paper line 3142), then Line 5's inertia - a transition in flight records the new target and
    spawns nothing, observing it at its own exit - then Lines 6-11 on the new target **and on
    whether the fiber is installed**: Lines 6-8 are L-Begin, premise `θ = Inactive`, and Lines
    9-11 are L-Leave, premise `θ = Active` and no premise on the target at all (§11.2).
    """
    one, two = frozendict({DB: 1}), frozendict({DB: 2})

    assert decide_refresh(target=one, recorded=one, in_flight=False, failed=False, installed=True) == "none"
    assert (
        decide_refresh(target=NoTarget, recorded=NoTarget, in_flight=False, failed=False, installed=False)
        == "none"
    )
    # Equal by value, not by identity: two recomputations of one resolution are two maps.
    assert (
        decide_refresh(
            target=frozendict({DB: 1}),
            recorded=frozendict({DB: 1}),
            in_flight=False,
            failed=False,
            installed=True,
        )
        == "none"
    )

    # Lines 6-8, L-Begin: an **uninstalled** fiber at a non-⊥ target, and nothing else.
    assert decide_refresh(target=two, recorded=one, in_flight=False, failed=False, installed=False) == "load"
    assert (
        decide_refresh(target=one, recorded=NoTarget, in_flight=False, failed=False, installed=False)
        == "load"
    )
    # Lines 9-11, L-Leave: a ⊥ target, **or** an installed fiber whose target moved anywhere.
    assert (
        decide_refresh(target=NoTarget, recorded=one, in_flight=False, failed=False, installed=True)
        == "unload"
    )
    assert decide_refresh(target=two, recorded=one, in_flight=False, failed=False, installed=True) == "unload"
    assert (
        decide_refresh(target=one, recorded=NoTarget, in_flight=False, failed=False, installed=True)
        == "unload"
    )

    # Inertia: Line 4 happens, Line 5 returns before any task is created - whichever of the two
    # branches the tag would otherwise have chosen.
    assert decide_refresh(target=two, recorded=one, in_flight=True, failed=False, installed=True) == "record"
    assert (
        decide_refresh(target=NoTarget, recorded=one, in_flight=True, failed=False, installed=True)
        == "record"
    )
    assert decide_refresh(target=two, recorded=one, in_flight=True, failed=False, installed=False) == "record"
    # Even in flight, an unchanged target is Line 3's no-op.
    assert decide_refresh(target=one, recorded=one, in_flight=True, failed=False, installed=True) == "none"


def test_failed_fiber_records_but_never_re_enters() -> None:
    """R-G: a failed fiber **records** the new target and spawns nothing, in both directions.

    Both directions means both branches Lines 6-11 would otherwise take: a target that becomes
    non-⊥ would be a `"load"` (L-Begin, "read as requiring an error-free fiber", paper line
    2909) and a target that becomes ⊥ would be an `"unload"` - and under R-G the second is
    equally impossible, a failed fiber being already INACTIVE holding nothing (Corollary 69),
    so there is no deactivation left to perform. Line 4's write still happens, which is what
    `inspection.explain()` renders and what gives eq. 49's amendment its content.

    Line 3's guard is still consulted first: a failed fiber whose target did not move answers
    `"none"`, because Line 4 is unconditional only *once that guard passes* (§2.5a L4). And
    `failed` is consulted **before** `installed` (§11.2), so a failed fiber records whatever
    its tag says - the last assertion, which is the state R-G says cannot arise and which must
    still not spawn an L-Leave if it does.
    """
    live, other = frozendict({DB: 1}), frozendict({DB: 2})

    assert (
        decide_refresh(target=live, recorded=NoTarget, in_flight=False, failed=True, installed=False)
        == "record"
    )
    assert (
        decide_refresh(target=other, recorded=live, in_flight=False, failed=True, installed=False) == "record"
    )
    assert (
        decide_refresh(target=NoTarget, recorded=live, in_flight=False, failed=True, installed=False)
        == "record"
    )
    assert decide_refresh(target=live, recorded=live, in_flight=False, failed=True, installed=False) == "none"
    assert (
        decide_refresh(target=other, recorded=live, in_flight=True, failed=True, installed=False) == "record"
    )
    assert (
        decide_refresh(target=other, recorded=live, in_flight=False, failed=True, installed=True) == "record"
    )


def test_decide_reload_exit() -> None:
    """Alg 5 Lines 17-23: `"active"` only on an unmoved target with nothing raised.

    "Regardless of whether the new target is ⊥ or a different set of providers" (paper line
    3221) the exit is `"chain_unload"`, and a raise forces it even against an unmoved target -
    §4.4 Failure's aborting L-Divert with the target-view premise dropped.
    """
    started, moved = frozendict({DB: 1}), frozendict({DB: 2})

    assert decide_reload_exit(target=started, started_against=started, raised=False) == "active"
    assert decide_reload_exit(target=started, started_against=started, raised=True) == "chain_unload"
    assert decide_reload_exit(target=moved, started_against=started, raised=False) == "chain_unload"
    assert decide_reload_exit(target=NoTarget, started_against=started, raised=False) == "chain_unload"
    # Line 17 compared literally, on an input no caller produces: `divert` spawns `reload` only
    # on a non-⊥ decided target and the chain at Lines 33-34 only when `fiber.target` is not ⊥,
    # so `started_against` is never ⊥ in the shell. The branch table is the printed comparison
    # rather than a second ⊥ test, and this pins which of the two it is.
    assert decide_reload_exit(target=NoTarget, started_against=NoTarget, raised=False) == "active"


def test_decide_unload_exit() -> None:
    """Alg 5 Lines 29-34: `"inactive"` or an immediate chain back into reload.

    Two branches and no third: under R-G a failure is INACTIVE plus an outcome, so there is no
    FAILED destination to land in (§2.5).
    """
    live = frozendict({DB: 1})

    assert decide_unload_exit(target=NoTarget, outcome=None, origin="none") == "inactive"
    assert decide_unload_exit(target=live, outcome=None, origin="none") == "chain_reload"
    assert decide_unload_exit(target=live, outcome=RuntimeError("boom"), origin="iteration") == "inactive"
    assert decide_unload_exit(target=NoTarget, outcome=RuntimeError("boom"), origin="iteration") == "inactive"


def test_recovery_failure_does_not_withhold_re_entry() -> None:
    """§1.7 `Origin`: an inverse that raised is not "an effect function that raised".

    Paper lines 2909-2910 withhold re-entry from an *iteration's* raise. A `RecoveryFailed`
    from an inverse is a case the paper is silent on, and conflating the two would let one bad
    inverse keep a fiber whose environment is perfectly healthy permanently dead. So the two
    origins part company at both decisions that read the outcome: `decide_unload_exit` chains
    back into reload for a `"recovery"` outcome whose target has returned, and `decide_refresh`
    takes `failed = origin == "iteration"`, so the same fiber is re-entered rather than merely
    recorded.
    """
    live = frozendict({DB: 1})
    inverse_raised = RuntimeError("an inverse raised")

    assert decide_unload_exit(target=live, outcome=inverse_raised, origin="recovery") == ("chain_reload")
    assert decide_unload_exit(target=live, outcome=inverse_raised, origin="iteration") == "inactive"
    # ⊥ still lands INACTIVE whatever the origin: there is nothing to chain into.
    assert decide_unload_exit(target=NoTarget, outcome=inverse_raised, origin="recovery") == ("inactive")

    # The same split at Lines 5-8, as the shell computes `failed` from the origin.
    def failed_for(origin: str) -> bool:
        return origin == "iteration"

    assert (
        decide_refresh(
            target=live,
            recorded=NoTarget,
            in_flight=False,
            failed=failed_for("recovery"),
            installed=False,
        )
        == "load"
    )
    assert (
        decide_refresh(
            target=live,
            recorded=NoTarget,
            in_flight=False,
            failed=failed_for("iteration"),
            installed=False,
        )
        == "record"
    )


# --- Algorithm 6's walk -------------------------------------------------------------------------


def _frame(
    uid: int,
    /,
    *,
    committed: View | None = None,
    inject: tuple[Key[Any, Any], ...] = (),
    is_root: bool = False,
    same_realm: bool = True,
) -> Frame:
    return Frame(
        uid=uid,
        committed=committed,
        inject=frozendict({key: None for key in inject}),
        is_root=is_root,
        same_realm=same_realm,
    )


def test_resolve_access() -> None:
    """Alg 6 Lines 3-7, in the printed order, over a materialized chain.

    Four claims: a committed binding is returned as the store's own record (R-C, so the caller
    reads a live value rather than a copy); a declared-but-uncommitted key is an
    `InactiveAccess`; a frame that neither commits nor declares the key is climbed **past**
    (§2.6), so `UndeclaredAccess` means "nobody from here to the root declares it"; and the
    declaration test precedes the root test, so the root declaring an uncommitted key raises
    `InactiveAccess` and not `UndeclaredAccess`.
    """
    host = FakeHost()
    provider = _row(host, provide=(DB,))
    db = _impl(DB, "dsn", provider)

    # The nearest committed binding wins, and wins over the same frame's declaration.
    accessor = _frame(1, committed=_view((DB, db)), inject=(DB,))
    assert resolve_access([accessor, _frame(2, is_root=True)], DB) is db

    # Declared, nothing committed: Line 5.
    with pytest.raises(InactiveAccess) as inactive:
        resolve_access([_frame(1, inject=(DB,)), _frame(2, is_root=True)], DB)
    assert inactive.value.key is DB
    assert inactive.value.fiber == 1

    # An uninvolved frame in the middle is climbed past, not refused at.
    chain = [
        _frame(1),
        _frame(2),
        _frame(3, committed=_view((DB, db)), inject=(DB,)),
        _frame(4, is_root=True),
    ]
    assert resolve_access(chain, DB) is db

    # Nobody declares it, all the way to the root: Line 6.
    with pytest.raises(UndeclaredAccess) as undeclared:
        resolve_access([_frame(1), _frame(2), _frame(3, is_root=True)], DB)
    assert undeclared.value.key is DB
    assert undeclared.value.fiber == 1  # the accessor, not the root

    # Line 5 before Line 6: the root declaring an uncommitted key is INACTIVE_ACCESS.
    with pytest.raises(InactiveAccess):
        resolve_access([_frame(1, inject=(DB,), is_root=True)], DB)

    # A committed view that does not bind the key is not an answer; the walk goes on.
    assert resolve_access([_frame(1, committed=_view()), _frame(2, committed=_view((DB, db)))], DB) is db

    # Two frames commit the key: the walk returns at the **first**, which is Line 4's "at the
    # first fiber whose committed view binds key" (paper line 3325) - the accessor's own
    # resolution shadows an ancestor's, rather than the outermost provider winning.
    nearer = _impl(DB, "nearer", provider)
    shadowing = [_frame(1, committed=_view((DB, nearer))), _frame(2, committed=_view((DB, db)))]
    assert resolve_access(shadowing, DB) is nearer


def test_resolve_access_passes_over_a_frame_of_another_realm() -> None:
    """Definition 24: what an ancestor committed or declared at its own realm is not the key the
    accessor resolves, so neither Line 4 nor Line 5 answers there and the walk climbs on. The
    root still ends it."""
    host = FakeHost()
    provider = _row(host, provide=(DB,))
    outer, inner = _impl(DB, "outer", provider), _impl(DB, "inner", provider)
    elsewhere = _frame(2, committed=_view((DB, outer)), inject=(DB,), same_realm=False)

    with pytest.raises(UndeclaredAccess):
        resolve_access([_frame(1), elsewhere, _frame(3, is_root=True)], DB)
    declaring = _frame(2, inject=(DB,), same_realm=False)  # Line 5 is skipped as well
    with pytest.raises(UndeclaredAccess):
        resolve_access([_frame(1), declaring, _frame(3, is_root=True)], DB)
    with pytest.raises(UndeclaredAccess) as at_root:
        resolve_access([_frame(1), _frame(2, inject=(DB,), is_root=True, same_realm=False)], DB)
    assert at_root.value.fiber == 1
    beyond = _frame(3, committed=_view((DB, inner)), is_root=True)
    assert resolve_access([_frame(1), elsewhere, beyond], DB) is inner


def test_resolve_access_on_an_exhausted_chain() -> None:
    """A chain with no root frame: `UndeclaredAccess`, never a sentinel.

    Algorithm 6's `repeat` terminates at Line 6, so the printed algorithm cannot reach this;
    a pure function over an `Iterable[Frame]` can be handed any chain, and "the walk found no
    declaration" is the answer Line 6 gives. Returning `None` instead is ruled out by paper
    line 3330: the mediated access "enforces the coeffect specification `d` at the point of
    use", in contrast to `ctx.get`, which never fails.
    """
    with pytest.raises(UndeclaredAccess):
        resolve_access([], DB)
    with pytest.raises(UndeclaredAccess) as exhausted:
        resolve_access([_frame(1), _frame(2)], DB)
    assert exhausted.value.fiber == 1  # the accessor
