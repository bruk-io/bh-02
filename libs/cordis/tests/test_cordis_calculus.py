"""§4.1-4.2: Definitions 48-57, the nine rules plus `L-Divert-Fail`, Definition 63 and Theorem
64 (well-formedness after **every** step, with no exemption for a failed row), Lemmas 59-62,
and the three nested equivalences, every one read through a per-key `≃_k`.

Every assertion here goes through `cordis.calculus`'s public surface: a `State` of `Row`s, a
`Step`, and the premise/conclusion pair `applicable`/`apply_step`. The fibers a binding names
are `conftest`'s `FakeFiber`, because `Impl` holds its provider as a `FiberLike` (R-C) and
everything the calculus reads off one is `impl.fiber.uid`.

Two conventions the module fixes and these tests pin, because a reader of the rules would
otherwise have to guess:

- a `Row.apply` is a tuple of `Stage`s — Definition 56's grammar as data — and the empty tuple
  is the unit iterator `ℑΓ` contains, which L-Finish lands;
- a `Stage` carries its own inverse's payload (`restore` for an operation, `uid` for an
  instantiation), which is what makes `apply_step` literally `edit ∘ state_map`.

Scheduling-order assertions are forbidden (§4.2): the rules are nondeterministic, so nothing
below asserts the order of `enabled`'s result.
"""

import dataclasses
from typing import Any

import pytest
from libs.cordis.tests.conftest import (
    CACHE,
    COUNTER,
    DB,
    IDS,
    LOG,
    PORT,
    FakeContext,
    FakeFiber,
    FakeHost,
)

from cordis import Component, FiberState, Impl, Key, KeyEq
from cordis.calculus import (
    NINE,
    EqLookup,
    Invertible,
    Root,
    Row,
    Rule,
    Spec,
    Stage,
    StageKind,
    State,
    Step,
    active_set,
    acyclic,
    applicable,
    apply_step,
    edit,
    enabled,
    precedence,
    projection_equiv,
    quiet,
    rename,
    sigma,
    sigma_at,
    state_equiv,
    state_map,
    store_equiv,
    store_equiv_at,
    support,
    vestigial,
    well_formed,
)
from cordis.decisions import digest

# --- building states ------------------------------------------------------------------------
# A `Row` is Definition 49's seven-tuple plus §4.4's outcome, so a test that wants to say one
# thing about one field would otherwise spell all eleven. These two builders are the only
# indirection in the file; everything else reads the rules.


def _row(
    *,
    inject: tuple[Key[Any, Any], ...] = (),
    provide: tuple[Key[Any, Any], ...] = (),
    apply: tuple[object, ...] = (),
    parent: Any = Root,
    table: frozendict[Any, Impl[Any]] | None = None,
    retired: bool = False,
    state: FiberState = FiberState.INACTIVE,
    remaining: tuple[object, ...] = (),
    accumulator: tuple[object, ...] = (),
    committed: frozendict[Key[Any, Any], Impl[Any]] | None = None,
    outcome: object | None = None,
) -> Row:
    """One registry row, with Definition 49's fresh values as the defaults."""
    return Row(
        inject=frozendict({key: None for key in inject}),
        provide=frozenset(provide),
        apply=apply,
        parent=parent,
        table=frozendict() if table is None else table,
        retired=retired,
        state=state,
        remaining=remaining,
        accumulator=accumulator,
        committed=committed,
        outcome=outcome,
    )


def _state(rows: dict[int, Row], /, *, next_uid: int | None = None) -> State:
    """A `γ` over the rows given, with `next_uid` past every name in use."""
    return State(
        fibers=frozendict(rows),
        next_uid=max(rows, default=0) + 1 if next_uid is None else next_uid,
    )


def _impl(key: Key[Any, Any], value: Any, uid: int, /) -> Impl[Any]:
    """One binding, naming `uid` as its provider the way a real `ctx.set` would."""
    host = FakeHost()
    fiber = FakeFiber(uid=uid)
    ctx = FakeContext(host, fiber)
    fiber.own_ctx = ctx
    fiber.own_parent = ctx
    return Impl(key, value, fiber, ctx)


def _table(*bindings: Impl[Any]) -> frozendict[Any, Impl[Any]]:
    """A fiber's own `σ_n`, at the one shared realm §4.1 reads every key at."""
    return frozendict({impl.key.own_realm: impl for impl in bindings})


def _key_eq(key: Key[Any, Any], /) -> KeyEq[Any]:
    """The key's own `≃_k`, and `==` for a key declaring none."""
    return key.eq if key.eq is not None else (lambda left, right: bool(left == right))


EQ: EqLookup = _key_eq
"""The lookup §1.8 describes, which every comparison below is read at.

Not `==`: paper lines 2416-2419 reject it outright, and `COUNTER` is the toy key that makes the
difference between the two comparisons observable."""


def _apply(state: State, step: Step, /) -> State:
    """Take one step, holding it to its own premises first."""
    assert applicable(state, step), f"{step.rule} is not applicable at {step.uid}"
    return apply_step(state, step)


ALL_RULES: tuple[Rule, ...] = (*NINE, "L-Divert-Fail")
"""The ten rules: `NINE` plus §4.4 Failure's route, which is a `Rule` and not a side route."""

ALL_KINDS: tuple[StageKind, ...] = ("provide", "operate", "restrict", "instantiate", "retire")
"""Definition 56's three forward forms and the two its inverses take (`StageKind`)."""

PROVIDES_DB = Spec(provide=frozenset({DB}), apply=(Stage("provide", key=DB, value="pg"),))
"""A provider of one key: Definition 56's provision stage, and nothing else."""

WANTS_DB = Spec(inject=frozendict({DB: None}))
"""A pure consumer: one declared key and the unit effect function."""

TUNES_DB = Spec(
    inject=frozendict({DB: None}),
    apply=(Stage("operate", key=DB, value="pg-tuned", restore="pg"),),
)
"""A consumer that operates on the key it declared — Definition 55 clause (1)'s outside write,
whose inverse "writes the same binding" back (paper lines 1970-1971)."""


def _provider_and_consumer() -> State:
    """An ACTIVE provider of `DB` and an INACTIVE consumer declaring it."""
    return _state(
        {
            1: _row(
                provide=(DB,),
                state=FiberState.ACTIVE,
                table=_table(_impl(DB, "pg", 1)),
                committed=frozendict(),
            ),
            2: _row(inject=(DB,)),
        }
    )


# --- Definition 48 and Definition 50 --------------------------------------------------------


def test_component_interface_is_immutable() -> None:
    """Def 48: `d`, `p`, `e` are fixed at entry, and no binding lands outside `p`."""
    component: Component[None] = Component(
        apply=lambda ctx, config: None,
        inject=frozendict({DB: None}),
        provide=frozenset({CACHE}),
        name="toy",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        component.provide = frozenset()  # type: ignore[misc]

    # Lemma 59(5) over a whole episode: `d`, `p`, `e` and `π` come into existence with the
    # entry and are never written again, whichever rule runs.
    start = _state({1: _row(provide=(DB,), apply=(Stage("provide", key=DB, value="pg"),))})
    interface = [(row.inject, row.provide, row.apply, row.parent) for row in start.fibers.values()]
    walked = start
    for step in (
        Step("L-Begin", 1),
        Step("L-Finish", 1),
        Step("O-Retire", 1),
        Step("L-Leave", 1),
        Step("L-Unload", 1),
    ):
        walked = _apply(walked, step)
        assert [
            (row.inject, row.provide, row.apply, row.parent) for row in walked.fibers.values()
        ] == interface

    # "no key outside `p` is one its effect function installs a binding at": the stage writes
    # nothing, so eq. 46's union over the ACTIVE fibers stays a function.
    outside = _state({1: _row(provide=(DB,), apply=(Stage("provide", key=CACHE, value="redis"),))})
    outside = _apply(outside, Step("L-Begin", 1))
    outside = _apply(outside, Step("L-Finish", 1))
    assert outside.fibers[1].table == frozendict()
    assert sigma(outside) == frozendict()


def test_names_are_opaque() -> None:
    """Def 50 / Lemma 61: a name is read only by comparison, so renaming commutes with a step."""
    start = _provider_and_consumer()
    bijection = {1: 41, 2: 42}

    def moved(step: Step, /) -> Step:
        parent = step.parent if step.parent is Root else bijection.get(step.parent, step.parent)
        return dataclasses.replace(step, uid=bijection[step.uid], parent=parent)

    # Every step the registry offers is offered under the renaming, at the renamed fiber, and
    # the two reach states that differ by the renaming alone.
    assert enabled(start), "the fixture should offer at least one lifecycle step"
    for step in enabled(start):
        renamed = rename(start, bijection)
        assert applicable(renamed, moved(step))
        reached = rename(apply_step(start, step), bijection)
        assert state_equiv(reached, apply_step(renamed, moved(step)), EQ)

    # Nothing reads a name's magnitude or its order: the same registry under names 41/42
    # answers every predicate the way it did under 1/2.
    far = rename(start, bijection)
    assert {bijection[uid] for uid in active_set(start)} == set(active_set(far))
    assert quiet(start) == quiet(far)
    assert store_equiv(start, far, EQ)


def test_renaming_reaches_every_name_and_demands_a_bijection() -> None:
    """Lemma 61: `χ ⋅ γ` replaces **every** name the state carries, and `χ` is a bijection.

    A program carries names too — an instantiation's stage holds the one it draws — and a
    component it instantiates carries a program of its own, so a renaming that moved the outer
    name and left the inner one would not be a group action and would leave a nested
    instantiation drawing a name of the old registry.
    """
    inner = Stage("instantiate", spec=WANTS_DB, uid=2)
    outer = Stage("instantiate", spec=Spec(apply=(inner,)), uid=3)
    nested = _state(
        {
            1: _row(apply=(outer,), remaining=(outer,), accumulator=(Stage("retire", uid=3),)),
            2: _row(parent=1),
            3: _row(parent=1),
        }
    )
    moved = rename(nested, {1: 11, 2: 12, 3: 13})

    assert frozenset(moved.fibers) == frozenset({11, 12, 13})
    assert moved.fibers[11].accumulator == (Stage("retire", uid=13),)
    renamed_outer = moved.fibers[11].remaining[0]
    assert isinstance(renamed_outer, Stage)
    assert renamed_outer.uid == 13
    assert renamed_outer.spec is not None
    assert renamed_outer.spec.apply == (dataclasses.replace(inner, uid=12),), (
        "a name one level down is a name of the same 𝔑"
    )
    assert moved.fibers[11].apply == moved.fibers[11].remaining

    # Equivariance over a round trip: the inverse renaming returns the state it started from.
    assert state_equiv(rename(moved, {11: 1, 12: 2, 13: 3}), nested, EQ)

    # And the mapping has to be injective on `dom(F_γ)`, the identity on the names it leaves
    # alone included: a collision would silently drop a row, which no later `≃` can see.
    with pytest.raises(ValueError, match="injective"):
        rename(nested, {1: 2})
    with pytest.raises(ValueError, match="injective"):
        rename(nested, {2: 7, 3: 7})


# --- the two projections (eq. 46 against eq. 47) ---------------------------------------------


def test_two_projections_differ_on_a_reloading_fiber() -> None:
    """Eq. 46 vs 47: `σ_γ` is the ACTIVE fibers' tables; `σ_γ^S` is every fiber's."""
    loading = _state(
        {
            1: _row(
                provide=(DB,),
                state=FiberState.LOADING,
                table=_table(_impl(DB, "pg", 1)),
                committed=frozendict(),
            )
        }
    )
    assert sigma(loading) == frozendict()
    assert [impl.key for impl in sigma_at(loading, {DB}).values()] == [DB]

    # The same table under an ACTIVE tag is in both, so the two differ by the control field
    # alone — which is why the §4.3 equivalences are read at eq. 47 (paper lines 1713-1714).
    active = _state({1: dataclasses.replace(loading.fibers[1], state=FiberState.ACTIVE)})
    assert [impl.key for impl in sigma(active).values()] == [DB]
    assert sigma_at(active, {DB}) == sigma_at(loading, {DB})

    # `σ_γ^S` is cut by keys and `σ_γ` is not: the restriction names which keys, the lifecycle
    # states name which fibers (Definition 51).
    assert sigma_at(active, {CACHE}) == frozendict()


# --- §4.2.1 orchestration -------------------------------------------------------------------


def test_o_insert_premises() -> None:
    """O-Insert refuses a duplicate name, a missing parent and an overlapping provision."""
    empty = _state({})
    first = Step("O-Insert", 1, insert=PROVIDES_DB)
    assert applicable(empty, first)
    one = _apply(empty, first)

    row = one.fibers[1]
    assert (row.state, row.retired, row.table, row.committed) == (
        FiberState.INACTIVE,
        False,
        frozendict(),
        None,
    )
    assert row.parent is Root

    assert not applicable(one, Step("O-Insert", 1, insert=WANTS_DB)), "a name in use is not fresh"
    assert not applicable(one, Step("O-Insert", 2, insert=WANTS_DB, parent=99)), "no such parent"
    assert not applicable(one, Step("O-Insert", 3, insert=PROVIDES_DB)), "DB is already claimed"
    assert not applicable(one, Step("O-Insert", 4)), "a step with no (d, p, e) is no O-Insert"

    # A child of a fiber that is present is admitted, and the provision premise is read at the
    # keys and not at the components.
    assert applicable(one, Step("O-Insert", 2, insert=WANTS_DB, parent=1))
    assert applicable(one, Step("O-Insert", 2, insert=Spec(provide=frozenset({CACHE}))))

    # Lemma 62(2)'s exception, and the reason `Runtime.remove` exists: a **vestigial** row is
    # invisible to every other premise and still blocks an O-Insert claiming a key of its `p_n`,
    # so a revision has to remove before it reinserts.
    spent = _state({1: _row(provide=(DB,), retired=True)})
    assert vestigial(spent) == frozenset({1})
    assert not applicable(spent, Step("O-Insert", 2, insert=PROVIDES_DB))
    assert applicable(_apply(spent, Step("O-Remove", 1)), Step("O-Insert", 2, insert=PROVIDES_DB))


def test_o_retire_is_unconditional_and_monotone() -> None:
    """O-Retire applies at every lifecycle state, writes `τ` alone, and never returns it to ⊥."""
    for state in FiberState:
        before = _state({1: _row(provide=(DB,), state=state, committed=frozendict())})
        assert applicable(before, Step("O-Retire", 1)), f"O-Retire must apply at {state}"
        after = _apply(before, Step("O-Retire", 1))
        assert after.fibers[1].retired
        assert dataclasses.replace(after.fibers[1], retired=False) == before.fibers[1]

    # Monotone (Lemma 59(5)): no rule writes `τ` back to ⊥, whichever one is taken at the row.
    retired = _state({1: _row(retired=True, state=FiberState.ACTIVE, committed=frozendict())})
    for rule in ALL_RULES:
        reached = apply_step(retired, Step(rule, 1, insert=WANTS_DB))
        if 1 in reached.fibers:
            assert reached.fibers[1].retired, f"{rule} returned τ to ⊥"


def test_o_remove_premises() -> None:
    """O-Remove refuses unless the row is retired, INACTIVE, empty-tabled and childless."""
    removable = _state({1: _row(retired=True)})
    assert applicable(removable, Step("O-Remove", 1))
    assert 1 not in _apply(removable, Step("O-Remove", 1)).fibers

    assert not applicable(_state({1: _row()}), Step("O-Remove", 1)), "not retired"
    assert not applicable(
        _state({1: _row(retired=True, state=FiberState.ACTIVE, committed=frozendict())}),
        Step("O-Remove", 1),
    ), "not INACTIVE"
    assert not applicable(
        _state({1: _row(retired=True, table=_table(_impl(DB, "pg", 1)))}), Step("O-Remove", 1)
    ), "its table still holds a binding"
    assert not applicable(_state({1: _row(retired=True), 2: _row(parent=1)}), Step("O-Remove", 1)), (
        "children are removed before their parent"
    )

    # Lemma 62: the row O-Remove accepts is exactly a vestigial one.
    assert vestigial(removable) == frozenset({1})
    assert vestigial(_state({1: _row(retired=True), 2: _row(parent=1)})) == frozenset()


def test_instantiation_inverse_is_retire() -> None:
    """Def 52: an instantiation's inverse is the O-Retire of the fiber it drew, never O-Remove."""
    parent = _state({1: _row(apply=(Stage("instantiate", spec=WANTS_DB, uid=7),), state=FiberState.INACTIVE)})
    walked = _apply(parent, Step("L-Begin", 1))
    walked = _apply(walked, Step("L-Finish", 1))

    child = walked.fibers[7]
    assert child.parent == 1
    assert (child.state, child.table, child.retired) == (FiberState.INACTIVE, frozendict(), False)
    assert walked.fibers[1].accumulator == (Stage("retire", uid=7),)

    # Applying the accumulator retires the child and leaves it in the registry: "O-Remove
    # carries premises, so an inverse built from it can fail to" (paper lines 1779-1781).
    walked = _apply(walked, Step("O-Retire", 1))
    walked = _apply(walked, Step("L-Leave", 1))
    walked = _apply(walked, Step("L-Unload", 1))
    assert 7 in walked.fibers, "the inverse retires rather than removes"
    assert walked.fibers[7].retired
    assert walked.fibers[1].accumulator == ()


# --- §4.2.2 lifecycle -----------------------------------------------------------------------


def test_l_begin() -> None:
    """L-Begin: only from INACTIVE, only on a non-⊥ target, and `ω` is that target."""
    ready = _provider_and_consumer()
    assert applicable(ready, Step("L-Begin", 2))
    begun = _apply(ready, Step("L-Begin", 2))

    row = begun.fibers[2]
    assert row.state is FiberState.LOADING
    assert row.committed is not None
    assert digest(row.committed) == frozendict({DB: 1})
    assert row.committed[DB] is ready.fibers[1].table[DB.own_realm], "ω holds the store's own Impl"
    assert row.accumulator == ()

    for state in (FiberState.LOADING, FiberState.ACTIVE, FiberState.UNLOADING):
        held = _state({**dict(ready.fibers), 2: _row(inject=(DB,), state=state, committed=frozendict())})
        assert not applicable(held, Step("L-Begin", 2)), f"L-Begin must not apply at {state}"

    # ⊥ either way it arises: a retired fiber, and a declared key whose provider is not ACTIVE.
    retired = _state({**dict(ready.fibers), 2: _row(inject=(DB,), retired=True)})
    assert not applicable(retired, Step("L-Begin", 2))
    mid_load = _state(
        {
            1: dataclasses.replace(ready.fibers[1], state=FiberState.LOADING),
            2: _row(inject=(DB,)),
        }
    )
    assert not applicable(mid_load, Step("L-Begin", 2))

    # R-D: a fiber declaring nothing has the real, falsy target `frozendict()`, not ⊥.
    bare = _state({1: _row()})
    assert applicable(bare, Step("L-Begin", 1))
    assert _apply(bare, Step("L-Begin", 1)).fibers[1].committed == frozendict()


def test_forward_steps_are_guarded() -> None:
    """L-Iter/L-Finish are refused once `target ≠ ω`, and they accumulate LIFO."""
    program = (Stage("provide", key=DB, value="pg"), Stage("provide", key=CACHE, value="redis"))
    start = _state({1: _row(provide=(DB, CACHE), apply=program)})
    loading = _apply(start, Step("L-Begin", 1))
    assert loading.fibers[1].remaining == program

    # Two iterations remaining is L-Iter; one is L-Finish, and never both.
    assert applicable(loading, Step("L-Iter", 1))
    assert not applicable(loading, Step("L-Finish", 1))
    stepped = _apply(loading, Step("L-Iter", 1))
    assert stepped.fibers[1].remaining == program[1:]
    assert stepped.fibers[1].accumulator == (Stage("restrict", key=DB),)
    assert [impl.key for impl in stepped.fibers[1].table.values()] == [DB]

    assert not applicable(stepped, Step("L-Iter", 1))
    done = _apply(stepped, Step("L-Finish", 1))
    assert done.fibers[1].state is FiberState.ACTIVE
    assert done.fibers[1].accumulator == (
        Stage("restrict", key=CACHE),
        Stage("restrict", key=DB),
    ), "the newest inverse is first, so the accumulator applies LIFO (R-A)"

    # The guard: once the target moves off `ω`, no forward step applies and L-Divert does.
    turned = _apply(loading, Step("O-Retire", 1))
    assert not applicable(turned, Step("L-Iter", 1))
    assert not applicable(turned, Step("L-Finish", 1))
    assert applicable(turned, Step("L-Divert", 1))

    # The same guard at the last iteration, where L-Finish would otherwise be offered.
    late = _apply(stepped, Step("O-Retire", 1))
    assert not applicable(late, Step("L-Finish", 1))
    assert applicable(late, Step("L-Divert", 1))

    # The unit iterator finishes: `ℑΓ` contains it, and a component with no stages is it.
    unit = _apply(_state({1: _row()}), Step("L-Begin", 1))
    assert unit.fibers[1].remaining == ()
    assert applicable(unit, Step("L-Finish", 1))
    assert _apply(unit, Step("L-Finish", 1)).fibers[1].state is FiberState.ACTIVE


def test_l_divert_alternatives() -> None:
    """L-Divert: only from Reloading, only on `target ≠ ω`, keeping the old `ω`; both ways."""
    program = (Stage("provide", key=DB, value="pg"), Stage("provide", key=CACHE, value="redis"))
    loading = _apply(_state({1: _row(provide=(DB, CACHE), apply=program)}), Step("L-Begin", 1))
    turned = _apply(loading, Step("O-Retire", 1))
    assert turned.fibers[1].committed == frozendict()

    landing = _apply(turned, Step("L-Divert", 1, landing=True))
    assert landing.fibers[1].state is FiberState.UNLOADING
    assert [impl.key for impl in landing.fibers[1].table.values()] == [DB], "the iteration landed"
    assert landing.fibers[1].accumulator == (Stage("restrict", key=DB),)
    assert landing.fibers[1].committed == turned.fibers[1].committed, "L-Divert keeps the old ω"

    aborting = _apply(turned, Step("L-Divert", 1, landing=False))
    assert aborting.fibers[1].state is FiberState.UNLOADING
    assert aborting.fibers[1].table == frozendict(), "the aborted iteration wrote nothing"
    assert aborting.fibers[1].accumulator == ()
    assert aborting.fibers[1].committed == turned.fibers[1].committed

    # `enabled` offers both alternatives and never `L-Divert-Fail`: whether an iteration raises
    # is the iteration's business, so a failure is not a step a schedule may pick (Theorem 73's
    # own rule list, paper lines 2539-2541).
    assert {(step.rule, step.landing) for step in enabled(turned)} == {
        ("L-Divert", True),
        ("L-Divert", False),
    }
    assert applicable(loading, Step("L-Divert-Fail", 1, error=RuntimeError("raised")))
    assert all(step.rule != "L-Divert-Fail" for step in enabled(loading))

    # And a step carrying no `Ξ` is no raise: admitting one would make `L-Divert-Fail` an
    # aborting L-Divert under another name, one that writes `outcome ← ⊥` over what a row held.
    assert not applicable(loading, Step("L-Divert-Fail", 1)), "a raise carries an error"

    # Only from Reloading, and only while the target differs.
    assert not applicable(loading, Step("L-Divert", 1)), "target still agrees with ω"
    for state in (FiberState.INACTIVE, FiberState.ACTIVE, FiberState.UNLOADING):
        elsewhere = _state({1: _row(retired=True, state=state, committed=frozendict())})
        assert not applicable(elsewhere, Step("L-Divert", 1)), f"L-Divert must not apply at {state}"


def test_l_leave_is_decision_only() -> None:
    """L-Leave writes the tag alone, and the table leaves `σ_γ` at once."""
    active = _state(
        {
            1: _row(
                provide=(DB,),
                retired=True,
                state=FiberState.ACTIVE,
                table=_table(_impl(DB, "pg", 1)),
                accumulator=(Stage("restrict", key=DB),),
                committed=frozendict(),
            )
        }
    )
    left = _apply(active, Step("L-Leave", 1))

    assert left.fibers[1].state is FiberState.UNLOADING
    assert dataclasses.replace(left.fibers[1], state=FiberState.ACTIVE) == active.fibers[1]
    assert left.fibers[1].table is active.fibers[1].table, "no binding moved"
    assert sigma(left) == frozendict(), "its table left σ_γ with the tag"
    assert sigma_at(left, {DB}) == sigma_at(active, {DB}), "and stayed in σ_γ^S"

    assert not applicable(
        _state({1: dataclasses.replace(active.fibers[1], retired=False)}), Step("L-Leave", 1)
    ), "L-Leave needs target ≠ ω"


def test_l_unload_guard() -> None:
    """L-Unload is refused while the fiber is relied upon, and is the one rule applying `g`."""
    provider = _impl(DB, "pg", 1)
    state = _state(
        {
            1: _row(
                provide=(DB,),
                retired=True,
                state=FiberState.UNLOADING,
                table=_table(provider),
                accumulator=(Stage("restrict", key=DB),),
                committed=frozendict(),
            ),
            2: _row(
                inject=(DB,),
                state=FiberState.ACTIVE,
                committed=frozendict({DB: provider}),
            ),
        }
    )
    assert not applicable(state, Step("L-Unload", 1)), "fiber 2 resolves DB to it"

    # No other rule applies the accumulator: the table is untouched until L-Unload.
    for rule in ALL_RULES:
        if rule in {"L-Unload", "O-Remove"}:
            continue
        reached = apply_step(state, Step(rule, 1, insert=WANTS_DB))
        assert reached.fibers[1].table == state.fibers[1].table, f"{rule} applied an accumulator"

    # The consumer's own target is ⊥ (DB has no ACTIVE provider), so it leaves and the guard
    # releases — which is the ordering discipline of §4.2.2, not a special case.
    walked = _apply(state, Step("L-Leave", 2))
    assert not applicable(walked, Step("L-Unload", 1))
    walked = _apply(walked, Step("L-Unload", 2))
    assert walked.fibers[2].committed is None

    assert applicable(walked, Step("L-Unload", 1))
    unloaded = _apply(walked, Step("L-Unload", 1))
    assert unloaded.fibers[1].state is FiberState.INACTIVE
    assert unloaded.fibers[1].table == frozendict(), "Corollary 69: the table is empty"
    assert unloaded.fibers[1].accumulator == ()
    assert unloaded.fibers[1].committed is None
    assert quiet(unloaded)


def test_failed_fiber_is_removable() -> None:
    """R-G: a failed fiber's `θ` is INACTIVE, so O-Remove accepts it and `vestigial` sees it."""
    loading = _apply(_state({1: _row(provide=(DB,))}), Step("L-Begin", 1))
    failure = RuntimeError("the second iteration raised")

    assert applicable(loading, Step("L-Divert-Fail", 1, error=failure))
    diverted = _apply(loading, Step("L-Divert-Fail", 1, error=failure))
    assert diverted.fibers[1].state is FiberState.UNLOADING
    assert diverted.fibers[1].outcome is failure

    settled = _apply(diverted, Step("L-Unload", 1))
    assert settled.fibers[1].state is FiberState.INACTIVE, "a failure is INACTIVE plus an outcome"
    assert settled.fibers[1].outcome is failure
    assert quiet(settled), "eq. 49's INACTIVE line is relaxed for a row carrying an outcome"
    assert enabled(settled) == (), "and §4.4 withholds its re-entry in the same breath"

    retired = _apply(settled, Step("O-Retire", 1))
    assert applicable(retired, Step("O-Remove", 1)), "the revision composite is failure's exit"
    assert vestigial(retired) == frozenset({1})
    assert 1 not in _apply(retired, Step("O-Remove", 1)).fibers

    # `L-Divert-Fail` drops L-Divert's premise on the target view and keeps everything else, so
    # it applies where the target still agrees with ω and L-Divert does not.
    assert not applicable(loading, Step("L-Divert", 1))
    assert state_map(loading, Step("L-Divert-Fail", 1)) == loading, "the failing iteration aborts"


def test_an_outcome_withholds_re_entry() -> None:
    """§4.4: "L-Begin is read as requiring an error-free fiber" (paper lines 2909-2910).

    The amendment that makes `quiet` admit a failed fiber and the one that withholds its
    re-entry are one sentence of the paper, so a model taking the first alone reports a
    quiescent state that still offers a step — and offers it at the one fiber
    `decisions.decide_refresh` answers `"record"` for for ever.
    """
    ready = _provider_and_consumer()
    raised = RuntimeError("the iteration raised")
    failed = _state(
        {
            1: ready.fibers[1],
            2: _row(inject=(DB,), outcome=raised),
        }
    )

    # Its target is not ⊥ — `target_view` keeps recomputing it (R-H) — and L-Begin is refused
    # on the outcome alone, which is the only premise that separates it from the ready fiber.
    assert applicable(ready, Step("L-Begin", 2)), "the same row without an outcome begins"
    assert not applicable(failed, Step("L-Begin", 2))
    assert quiet(failed)
    assert enabled(failed) == (), "Theorem 73(1) reads both ways at a failed fiber"

    # A revision is the exit, and its O-Insert writes a row carrying no outcome (paper line
    # 2912), which is the only thing that lets the fiber begin again.
    revised = _apply(_apply(failed, Step("O-Retire", 2)), Step("O-Remove", 2))
    revised = _apply(revised, Step("O-Insert", 2, insert=WANTS_DB))
    assert revised.fibers[2].outcome is None
    assert applicable(revised, Step("L-Begin", 2))

    # Monotone, like `τ`: no rule returns an outcome to ⊥, whichever one is taken at the row.
    for rule in ALL_RULES:
        for state in (FiberState.INACTIVE, FiberState.LOADING, FiberState.ACTIVE, FiberState.UNLOADING):
            carrying = _state({1: _row(inject=(DB,), state=state, committed=frozendict(), outcome=raised)})
            reached = apply_step(carrying, Step(rule, 1, insert=WANTS_DB))
            if 1 in reached.fibers:
                assert reached.fibers[1].outcome is raised, f"{rule} returned the outcome to ⊥"


# --- Definition 55 / Lemma 57 ---------------------------------------------------------------


def _differs(before: State, after: State, /) -> dict[int, tuple[str, ...]]:
    """Which field of which row two states differ in — Definition 55's write inventory."""
    assert frozenset(before.fibers) == frozenset(after.fibers), "dom(F) moved"
    return {
        uid: tuple(
            field.name
            for field in dataclasses.fields(Row)
            if getattr(row, field.name) != getattr(after.fibers[uid], field.name)
        )
        for uid, row in before.fibers.items()
    }


def test_confinement_from_stage_grammar() -> None:
    """Lemma 57: every form of Definition 56's grammar is confined to the fiber taking it."""
    provider = _impl(DB, "pg", 1)
    base = {
        1: _row(provide=(DB,), state=FiberState.ACTIVE, table=_table(provider), committed=frozendict()),
        2: _row(
            inject=(DB,),
            provide=(CACHE,),
            state=FiberState.LOADING,
            committed=frozendict({DB: provider}),
        ),
        3: _row(state=FiberState.ACTIVE, committed=frozendict()),
    }

    # A provision stage at a key of `p_n` writes `σ_n` and nothing else.
    provision = _state(
        {**base, 2: dataclasses.replace(base[2], remaining=(Stage("provide", key=CACHE, value="redis"),))}
    )
    moved = state_map(provision, Step("L-Finish", 2))
    assert _differs(provision, moved) == {1: (), 2: ("table",), 3: ()}

    # An operation stage at a key of `d_n` writes the *provider's* table, at that key alone and
    # with its domain unchanged — Definition 55 clause (1)'s one permitted outside write.
    operation = _state(
        {
            **base,
            2: dataclasses.replace(base[2], remaining=(Stage("operate", key=DB, value="pg2", restore="pg"),)),
        }
    )
    moved = state_map(operation, Step("L-Finish", 2))
    assert _differs(operation, moved) == {1: ("table",), 2: (), 3: ()}
    assert frozenset(moved.fibers[1].table) == frozenset(operation.fibers[1].table)
    assert moved.fibers[1].table[DB.own_realm].value == "pg2"
    assert moved.fibers[1].table[DB.own_realm].fiber.uid == 1, "the binding keeps its provider"

    # An instantiation adds the entry O-Insert adds, holding an empty table, and writes no
    # control field of a fiber already present.
    instantiation = _state(
        {**base, 2: dataclasses.replace(base[2], remaining=(Stage("instantiate", spec=WANTS_DB, uid=9),))}
    )
    grown = state_map(instantiation, Step("L-Finish", 2))
    assert frozenset(grown.fibers) == frozenset({1, 2, 3, 9})
    without_child = _state({uid: row for uid, row in grown.fibers.items() if uid != 9})
    assert _differs(instantiation, without_child) == {1: (), 2: (), 3: ()}
    assert grown.fibers[9].table == frozendict()

    # A stage outside the grammar at `n` is not a member of `ℑ_𝒜(n)`, and writes nothing.
    for outside in (
        Stage("provide", key=LOG, value=[]),
        Stage("operate", key=PORT, value=5432, restore=0),
    ):
        stranger = _state({**base, 2: dataclasses.replace(base[2], remaining=(outside,))})
        assert state_map(stranger, Step("L-Finish", 2)) == stranger


def test_an_instantiation_carries_its_o_insert_premises() -> None:
    """Def 52: the primitive "takes the O-Insert of that component", premises and all.

    "The rule draws the name, subject to the freshness premise of O-Insert" (paper lines
    1776-1777), and Table 1 (lines 2051-2053) has an instantiating `Ψ^t` carry "the writes of
    the O-Insert row at the name it draws" — so an instantiation the premises refuse is an
    iteration that does not yield, and no forward rule applies. Reading only the freshness half
    let an instantiation write a second claim on a provided key: Definition 63 clause (2) broken
    by an **applicable** step, which is Theorem 64 false.
    """
    provider = _row(
        provide=(DB,), state=FiberState.ACTIVE, table=_table(_impl(DB, "pg", 1)), committed=frozendict()
    )
    takes_db = Spec(provide=frozenset({DB}))

    def loading(stage: Stage, /) -> State:
        return _state(
            {
                1: provider,
                2: _row(state=FiberState.LOADING, remaining=(stage,), committed=frozendict()),
            }
        )

    # The provision premise: `DB` has one possible provider, so the instantiation cannot take
    # its O-Insert, and the rule whose premise reads the iteration says so.
    conflicting = loading(Stage("instantiate", spec=takes_db, uid=9))
    assert well_formed(conflicting)
    assert not applicable(conflicting, Step("L-Finish", 2)), "the iteration does not yield"
    assert not applicable(conflicting, Step("L-Iter", 2))
    assert state_map(conflicting, Step("L-Finish", 2)) == conflicting
    assert well_formed(apply_step(conflicting, Step("L-Finish", 2))), (
        "Theorem 64: no step leaves two fibers claiming one key"
    )

    # The same component at a key nobody provides is admitted, which is what makes the refusal
    # a premise on the state and not a prohibition on the component.
    free = loading(Stage("instantiate", spec=Spec(provide=frozenset({CACHE})), uid=9))
    assert applicable(free, Step("L-Finish", 2))
    assert well_formed(_apply(free, Step("L-Finish", 2)))

    # The freshness premise, and the reason it has to be a premise rather than a silent no-op:
    # the inverse of an instantiation is the O-Retire of the name it drew, so a stage naming a
    # fiber it never drew would have an L-Unload retire a stranger (Lemma 59(5)).
    stale = loading(Stage("instantiate", spec=WANTS_DB, uid=1))
    assert not applicable(stale, Step("L-Finish", 2)), "name 1 is not fresh"
    assert state_map(stale, Step("L-Finish", 2)) == stale

    # A fiber holding such a program is not stranded: the shell's `Context.use` consults the
    # same `plan_insert` and raises where it refuses, so the calculus's answer is the raise.
    refused = RuntimeError("provision conflict")
    assert applicable(conflicting, Step("L-Divert-Fail", 2, error=refused))
    aborted = _apply(conflicting, Step("L-Divert-Fail", 2, error=refused))
    assert aborted.fibers[2].outcome is refused
    assert well_formed(aborted)

    # And an aborting L-Divert is still available while the target differs, where the landing
    # alternative is not — the disjunction's first alternative needing no iteration to hold.
    turned = _state(
        {
            **dict(conflicting.fibers),
            2: dataclasses.replace(conflicting.fibers[2], retired=True),
        }
    )
    assert {(step.rule, step.landing) for step in enabled(turned) if step.uid == 2} == {("L-Divert", False)}

    # An instantiation stage recording **no** drawn name, or no component, is half a primitive
    # and not an iteration either: Definition 52's O-Insert needs both. This is the one demand
    # the calculus makes of whoever records a history — a projector that forgets the uid the
    # runtime drew leaves its fiber refusing every forward step rather than quietly landing one
    # whose inverse retires nobody, which is the loud failure and the one worth having.
    for partial in (Stage("instantiate", spec=WANTS_DB), Stage("instantiate", uid=9)):
        half = loading(partial)
        assert not applicable(half, Step("L-Finish", 2)), f"{partial} is not an iteration"
        assert not applicable(half, Step("L-Iter", 2))
        assert state_map(half, Step("L-Finish", 2)) == half
        assert applicable(half, Step("L-Divert-Fail", 2, error=refused)), "the raise is still the exit"


# --- Definition 58 --------------------------------------------------------------------------


def _every_rule_step() -> tuple[Step, ...]:
    """One step per rule, over the ten `Rule` members."""
    return tuple(Step(rule, 2, insert=WANTS_DB, parent=1) for rule in ALL_RULES)


def test_step_factorization_and_the_write_seam() -> None:
    """Def 58: `γ^{t+1} = edit^t(Ψ^t(γ^t))`, and the two halves write disjoint fields."""
    provider = _impl(DB, "pg", 1)
    state = _state(
        {
            1: _row(provide=(DB,), state=FiberState.ACTIVE, table=_table(provider), committed=frozendict()),
            2: _row(
                inject=(DB,),
                provide=(CACHE,),
                state=FiberState.LOADING,
                remaining=(Stage("provide", key=CACHE, value="redis"),),
                accumulator=(Stage("restrict", key=LOG),),
                committed=frozendict({DB: provider}),
            ),
        }
    )
    for step in _every_rule_step():
        assert apply_step(state, step) == edit(state_map(state, step), step)

    # The content of "both are fixed by `step^t` together with `γ^t`" (paper line 2023): the
    # values an `edit^t` assigns do not move when it is applied to `Ψ^t(γ^t)` instead of to
    # `γ^t`. An operation is the case that pins it — its inverse writes back the value it
    # displaced, which `Ψ^t` has already overwritten, so a model computing `h` from the state
    # it is handed would fold a no-op restore here and differ.
    operating = _state(
        {
            **dict(state.fibers),
            2: dataclasses.replace(
                state.fibers[2], remaining=(Stage("operate", key=DB, value="pg2", restore="pg"),)
            ),
        }
    )
    for subject in (state, operating):
        for step in _every_rule_step():
            direct = edit(subject, step)
            through = apply_step(subject, step)
            assert frozenset(direct.fibers) == frozenset(through.fibers)
            for uid, row in direct.fibers.items():
                assert dataclasses.replace(row, table=through.fibers[uid].table) == through.fibers[uid], (
                    f"{step.rule}'s edit assigned a value that moved with Ψ"
                )

    # Lemma 59(1) and (3): a table moves only inside a `Ψ^t`, and an `edit^t` writes none.
    for step in _every_rule_step():
        if step.rule in {"O-Insert", "O-Remove"}:
            continue  # the two rules whose edit writes dom(F_γ) instead
        edited = edit(state, step)
        assert {uid: row.table for uid, row in edited.fibers.items()} == {
            uid: row.table for uid, row in state.fibers.items()
        }, f"{step.rule}'s edit wrote a table"

    # ... and a `Ψ^t` writes no control field of a fiber present at `γ^t`.
    for step in _every_rule_step():
        moved = state_map(state, step)
        for uid, row in state.fibers.items():
            assert dataclasses.replace(moved.fibers[uid], table=row.table) == row, (
                f"{step.rule}'s state map wrote a control field of {uid}"
            )


# --- Definition 63 / Theorem 64 -------------------------------------------------------------


def test_well_formedness_clauses() -> None:
    """Def 63: the four clauses, each one broken on its own, and no exemption for a failure."""
    provider = _impl(DB, "pg", 1)
    good = _state(
        {
            1: _row(provide=(DB,), state=FiberState.ACTIVE, table=_table(provider), committed=frozendict()),
            2: _row(inject=(DB,), state=FiberState.ACTIVE, parent=1, committed=frozendict({DB: provider})),
        }
    )
    assert well_formed(good)

    assert not well_formed(_state({1: _row(parent=99)})), "(1) a parent pointer outside dom(F)"
    assert not well_formed(_state({1: _row(provide=(DB,)), 2: _row(provide=(DB, CACHE))})), (
        "(2) two provisions meeting"
    )
    assert not well_formed(
        _state({**dict(good.fibers), 2: dataclasses.replace(good.fibers[2], committed=frozendict())})
    ), "(3) ω is not total on d"
    assert not well_formed(
        _state(
            {
                1: dataclasses.replace(good.fibers[1], state=FiberState.INACTIVE, committed=None),
                2: good.fibers[2],
            }
        )
    ), "(4) ω names a fiber that is not installed"

    # R-H and R-G together: a failed fiber is INACTIVE, carries an outcome, and still has a
    # recomputed, non-⊥ target. Clauses (3) and (4) are guarded by `installed_n`, so it is well
    # formed — and an exemption here would weaken Theorem 64 for every fiber.
    failed = _state(
        {
            1: good.fibers[1],
            2: _row(inject=(DB,), parent=1, outcome=RuntimeError("raised"), state=FiberState.INACTIVE),
        }
    )
    assert well_formed(failed)
    assert quiet(failed)


def test_preservation_over_an_episode() -> None:
    """Thm 64: well-formedness holds after **every** step, not only at a quiescent state."""
    start = _state(
        {
            1: Row(
                inject=frozendict(),
                provide=frozenset({DB}),
                apply=(
                    Stage("provide", key=DB, value="pg"),
                    Stage("instantiate", spec=WANTS_DB, uid=5),
                ),
                parent=Root,
                table=frozendict(),
                retired=False,
                state=FiberState.INACTIVE,
                remaining=(),
                accumulator=(),
                committed=None,
            )
        }
    )
    walked = start
    assert well_formed(walked)
    for step in (
        Step("O-Insert", 2, insert=TUNES_DB),
        Step("L-Begin", 1),
        Step("L-Iter", 1),
        Step("L-Finish", 1),
        Step("L-Begin", 2),
        Step("L-Finish", 2),
    ):
        walked = _apply(walked, step)
        assert well_formed(walked), f"{step.rule}({step.uid}) left the registry ill formed"

    # The consumer's operation moved the value in its provider's table (Definition 55 clause
    # (1)'s one outside write), so the restore its accumulator holds is what has to run.
    assert walked.fibers[1].table[DB.own_realm].value == "pg-tuned"

    for step in (
        Step("O-Retire", 2),
        Step("L-Leave", 2),
        Step("L-Unload", 2),
    ):
        walked = _apply(walked, step)
        assert well_formed(walked), f"{step.rule}({step.uid}) left the registry ill formed"

    assert walked.fibers[1].table[DB.own_realm].value == "pg", (
        "the accumulator restored what the operation displaced"
    )
    assert walked.fibers[1].table[DB.own_realm].fiber.uid == 1, "and left it at its provider"

    for step in (
        Step("O-Retire", 1),
        Step("L-Leave", 1),
        Step("L-Unload", 1),
    ):
        walked = _apply(walked, step)
        assert well_formed(walked), f"{step.rule}({step.uid}) left the registry ill formed"

    assert quiet(walked)
    assert walked.fibers[1].table == frozendict(), "Corollary 69 at the end of the episode"
    assert walked.fibers[5].retired, "the instantiation's inverse ran"
    assert not enabled(walked), "a quiescent state offers no lifecycle step here"


# --- Definition 33's three nested equivalences -----------------------------------------------


def test_equivalences_are_strictly_nested() -> None:
    """Def 33: `≃ ⟹ ≃_K ⟹ ≃_S`, each strictly, and all strictly coarser than `==`."""
    counted = _state(
        {1: _row(provide=(COUNTER,), state=FiberState.ACTIVE, table=_table(_impl(COUNTER, 1, 1)))}
    )
    rewound = _state(
        {1: _row(provide=(COUNTER,), state=FiberState.ACTIVE, table=_table(_impl(COUNTER, 7, 1)))}
    )

    # Coarser than `==`: `COUNTER`'s own `≃_k` forgets a monotone counter (paper lines
    # 2416-2419), so the two states are `≃`-equal and not equal.
    assert counted != rewound
    assert store_equiv(counted, rewound, EQ)
    assert state_equiv(counted, rewound, EQ)

    # `≃ ⟹ ≃_K`, strictly: two states agreeing on every table and differing in a control field.
    tagged = _state({1: dataclasses.replace(counted.fibers[1], retired=True)})
    assert store_equiv(counted, tagged, EQ)
    assert not state_equiv(counted, tagged, EQ)

    # And `≃_K` is read at eq. 47, not at eq. 46: "a write to a lifecycle state can move a
    # table into or out of `σ_γ` with every binding left as it stands, whereas `σ_γ^S` moves
    # only where some binding does" (paper lines 1713-1714). An L-Leave is such a write, and it
    # must not move `≃_K` — which a comparison read at `σ_γ` would.
    left_behind = _state({1: dataclasses.replace(counted.fibers[1], state=FiberState.UNLOADING)})
    assert sigma(left_behind) == frozendict()
    assert store_equiv(counted, left_behind, EQ)
    assert store_equiv_at(counted, left_behind, {COUNTER}, EQ)
    assert not state_equiv(counted, left_behind, EQ)

    # `≃_K ⟹ ≃_S`, strictly: two states differing at a key outside `S`.
    with_cache = _state(
        {
            1: dataclasses.replace(
                counted.fibers[1],
                provide=frozenset({COUNTER, CACHE}),
                table=_table(_impl(COUNTER, 1, 1), _impl(CACHE, "redis", 1)),
            )
        }
    )
    assert store_equiv_at(counted, with_cache, {COUNTER}, EQ)
    assert not store_equiv(counted, with_cache, EQ)

    # A key whose values genuinely differ separates every one of the three.
    moved = _state(
        {1: _row(provide=(CACHE,), state=FiberState.ACTIVE, table=_table(_impl(CACHE, "other", 1)))}
    )
    only_cache = _state(
        {1: _row(provide=(CACHE,), state=FiberState.ACTIVE, table=_table(_impl(CACHE, "redis", 1)))}
    )
    assert not store_equiv_at(only_cache, moved, {CACHE}, EQ)
    assert not store_equiv(only_cache, moved, EQ)
    assert not state_equiv(only_cache, moved, EQ)
    assert projection_equiv(only_cache, only_cache, {CACHE}, EQ)

    # An ill-typed comparison the relations must not make: `==` on the values would call a
    # provider's identity a difference, and `≃_K` reads values alone.
    reinstalled = _state(
        {1: _row(provide=(CACHE,), state=FiberState.ACTIVE, table=_table(_impl(CACHE, "redis", 1)))}
    )
    assert store_equiv(only_cache, reinstalled, EQ)


def test_control_fields_of_function_type_are_read_up_to_the_equivalence() -> None:
    """Eq. 54 through paper line 2043: `e_n` and the `g` inside `θ_n` are compared as Definition
    34 compares iterators — up to `≃`, never by `==`.

    An operation's inverse carries the value it displaced, so it is a *store* value sitting in a
    control field. Comparing the accumulator with `==` makes a key whose `≃_k` forgets its value
    separate two states that `≃_K` identifies, which is the strictly stronger and sometimes false
    claim lines 2416-2419 reject — and it would fail every §4.3 property stated up to `≃` the
    moment a program operates on such a key.
    """
    program = (Stage("operate", key=COUNTER, value=2, restore=1),)
    rewound = (Stage("operate", key=COUNTER, value=8, restore=7),)

    def counting(stages: tuple[object, ...], value: int, /) -> State:
        return _state(
            {
                1: _row(
                    provide=(COUNTER,),
                    apply=stages,
                    state=FiberState.ACTIVE,
                    table=_table(_impl(COUNTER, value, 1)),
                    accumulator=stages,
                    committed=frozendict(),
                )
            }
        )

    counted, turned = counting(program, 1), counting(rewound, 7)
    assert counted != turned
    assert store_equiv(counted, turned, EQ), "the tables are ≃_K-equal: COUNTER forgets its value"
    assert state_equiv(counted, turned, EQ), "and so are the accumulators that restore them"
    assert projection_equiv(counted, turned, {COUNTER}, EQ)

    # Everything a stage names rather than values is still read by equality, as Definition 34
    # reads a base type: a different key, a different kind, a different drawn name, a different
    # declaration, and a program of a different length each separate the two states.
    for apart in (
        (Stage("operate", key=CACHE, value=2, restore=1),),
        (Stage("provide", key=COUNTER, value=2),),
        (Stage("instantiate", spec=WANTS_DB, uid=4),),
        (Stage("operate", key=COUNTER, value=2, restore=1), Stage("restrict", key=COUNTER)),
        ("an opaque iteration",),
    ):
        assert not state_equiv(counted, counting(apart, 1), EQ), f"{apart} is not this accumulator"

    # A name a nested program draws is read the same way, and a value inside one is not.
    def nesting(uid: int, value: int, /) -> State:
        inner = Stage("provide", key=COUNTER, value=value)
        return counting((Stage("instantiate", spec=Spec(apply=(inner,)), uid=uid),), 1)

    assert state_equiv(nesting(4, 1), nesting(4, 9), EQ), "COUNTER forgets it one level down too"
    assert not state_equiv(nesting(4, 1), nesting(5, 1), EQ), "the name it draws is read"


# --- Definition 72 / Definition 74 ----------------------------------------------------------


def test_precedence_acyclicity(
    confluent: tuple[Component[Any], ...], cycle: tuple[Component[Any], ...]
) -> None:
    """Def 72: `≺` acyclicity is an assumption, and `acyclic` finds the cycle when it fails."""
    graph = precedence(confluent)
    assert acyclic(graph) is None

    names = {component.name for component in confluent}
    assert frozenset(graph) == names
    assert "consume_db" in graph["provide_db"], "provide_db ≺ consume_db"
    assert "provide_db" not in graph["consume_db"]

    found = acyclic(precedence(cycle))
    assert found == frozenset({"left_from_right", "right_from_left"})

    # A component declaring a key it provides itself is `n ≺ n`, which is a cycle like any
    # other (paper lines 2532-2533).
    selfish: Component[None] = Component(
        apply=lambda ctx, config: None,
        inject=frozendict({DB: None}),
        provide=frozenset({DB}),
        name="selfish",
    )
    assert acyclic(precedence((selfish,))) == frozenset({"selfish"})


def test_precedence_keeps_components_of_one_name_apart() -> None:
    """Def 72 is over fiber names, which are unique, and a component's name is not (it defaults
    to its function's). A later component of the same name must not erase an earlier one's
    edges, nor lend it a cycle that is not there."""

    def made(name: str, inject: tuple[Key[Any], ...], provide: tuple[Key[Any], ...]) -> Component[None]:
        return Component(
            apply=lambda ctx, config: None,
            inject=frozendict(dict.fromkeys(inject)),
            provide=frozenset(provide),
            name=name,
        )

    looped = (made("setup", (CACHE,), (DB,)), made("other", (DB,), (CACHE,)))
    found = acyclic(precedence(looped))
    assert found == frozenset({"setup", "other"})

    hidden = precedence((*looped, made("setup", (), (PORT,))))
    assert acyclic(hidden) is not None, "the second `setup` hid the first one's edge"
    assert len(hidden) == 3

    # `setup` -> `middle` -> `setup` is a chain, not a cycle, for two different `setup`s
    chain = (
        made("setup", (), (DB,)),
        made("middle", (DB,), (CACHE,)),
        made("setup", (CACHE,), ()),
    )
    assert acyclic(precedence(chain)) is None


def test_support_set() -> None:
    """Def 74 / Lemma 75: `A` is the one solution, read off `(τ, π, d, p)` alone."""
    provider = _impl(DB, "pg", 1)
    state = _state(
        {
            1: _row(provide=(DB,), state=FiberState.ACTIVE, table=_table(provider)),
            2: _row(inject=(DB,), state=FiberState.ACTIVE, committed=frozendict({DB: provider})),
            3: _row(parent=2),
            4: _row(retired=True),
            5: _row(inject=(LOG,)),
            6: _row(parent=4),
        }
    )
    assert support(state) == frozenset({1, 2, 3})

    # Lemma 75: the solution reads four fields, so moving a lifecycle state, a table or a
    # committed view cannot move it.
    shuffled = _state(
        {
            **dict(state.fibers),
            1: dataclasses.replace(state.fibers[1], state=FiberState.INACTIVE, table=frozendict()),
            2: dataclasses.replace(state.fibers[2], state=FiberState.UNLOADING),
        }
    )
    assert support(shuffled) == support(state)

    # The least solution, which is what §6.5 fixes: a mutual-provider pair is unsupported, so a
    # cycle reads as the permanently inactive thing it is rather than as supported by itself.
    mutual = _state(
        {
            1: _row(inject=(CACHE,), provide=(DB,)),
            2: _row(inject=(DB,), provide=(CACHE,)),
        }
    )
    assert support(mutual) == frozenset()

    # Retiring a parent takes its whole subtree out of `A` at once.
    assert support(_state({1: _row(retired=True), 2: _row(parent=1)})) == frozenset()


def test_every_stage_kind_threads_through_a_step() -> None:
    """Def 56: the relation is total over the grammar, inverse forms included.

    A `Row.accumulator` holds `"restrict"` and `"retire"` stages, and nothing stops a program
    from holding one too — a recorded history is replayed by `trace`, which has no grammar
    checker and should not need one. So every kind takes a step, none raises, and none leaves
    the registry ill formed; the two that are no-ops here are the two whose effect needs state
    this fixture does not have (a binding to remove, a fiber to retire).
    """
    for kind in ALL_KINDS:
        stage = Stage(kind, key=DB, value="pg", restore="pg", spec=WANTS_DB, uid=9)
        state = _state(
            {
                1: _row(
                    provide=(DB,),
                    state=FiberState.LOADING,
                    remaining=(stage,),
                    committed=frozendict(),
                )
            }
        )
        after = _apply(state, Step("L-Finish", 1))
        assert after.fibers[1].state is FiberState.ACTIVE, f"{kind} did not land"
        assert well_formed(after), f"{kind} left the registry ill formed"

    # A token the grammar does not name is the unit iteration: it writes nothing and yields no
    # inverse, which is what lets a `Row` built by a unit that knows nothing of `Stage` thread
    # through every rule.
    opaque = _state(
        {1: _row(state=FiberState.LOADING, remaining=("an opaque iteration",), committed=frozendict())}
    )
    landed = _apply(opaque, Step("L-Finish", 1))
    assert landed.fibers[1].accumulator == ()
    assert landed.fibers[1].table == frozendict()


# --- eq. 31 and Definition 56: operations, and what a forward iteration may be ----------------


def _added(table: frozenset[str], entry: str, /) -> frozenset[str]:
    return table | {entry}


def _dropped(table: frozenset[str], entry: str, /) -> frozenset[str]:
    return table - {entry}


TAG = Invertible(forward=_added, backward=_dropped)
"""A table registration, Definition 46's own example of a commutative operation."""


def test_unloading_one_operator_leaves_the_others_contribution() -> None:
    """Theorem 68 over operations (eq. 31, Definition 46): two consumers of one commutative key
    each add an entry of their own, and unloading either withdraws that entry alone, though the
    other was added after it. A constant write cannot say this: its inverse writes back the
    value from before, the other fiber's entry gone with it."""
    holds = Spec(provide=frozenset({IDS}), apply=(Stage("provide", key=IDS, value=frozenset()),))

    def tagging(tag: str, /) -> Spec:
        return Spec(inject=frozendict({IDS: None}), apply=(Stage("operate", key=IDS, value=tag, op=TAG),))

    def held(state: State, /) -> object:
        return state.fibers[1].table[IDS.own_realm].value

    walked = _state({})
    for step in (
        Step("O-Insert", 1, insert=holds),
        Step("L-Begin", 1),
        Step("L-Finish", 1),
        Step("O-Insert", 2, insert=tagging("two")),
        Step("O-Insert", 3, insert=tagging("three")),
        Step("L-Begin", 2),
        Step("L-Finish", 2),
        Step("L-Begin", 3),
        Step("L-Finish", 3),
    ):
        walked = _apply(walked, step)
    assert held(walked) == frozenset({"two", "three"})

    for step in (Step("O-Retire", 2), Step("L-Leave", 2), Step("L-Unload", 2)):
        walked = _apply(walked, step)
    assert held(walked) == frozenset({"three"})


STACK: Key[tuple[str, ...]] = Key("stack")


def _pushed(stack: tuple[str, ...], entry: str, /) -> tuple[str, ...]:
    return (*stack, entry)


def _popped(stack: tuple[str, ...], entry: str, /) -> tuple[str, ...]:
    """The inverse of a push **where it was applied**: it takes its own entry off the top, and
    does nothing to a stack whose top is another's."""
    return stack[:-1] if stack[-1:] == (entry,) else stack


PUSH = Invertible(forward=_pushed, backward=_popped)


def test_l_unload_applies_the_accumulator_newest_first() -> None:
    """Theorem 16 and Definition 18 in the oracle: two inverses that do not commute, so the
    order L-Unload applies them in is read off the value and not off the tuple's layout."""
    holds = Spec(provide=frozenset({STACK}), apply=(Stage("provide", key=STACK, value=()),))
    pushes = Spec(
        inject=frozendict({STACK: None}),
        apply=(
            Stage("operate", key=STACK, value="a", op=PUSH),
            Stage("operate", key=STACK, value="b", op=PUSH),
        ),
    )

    def held(state: State, /) -> object:
        return state.fibers[1].table[STACK.own_realm].value

    walked = _state({})
    for step in (
        Step("O-Insert", 1, insert=holds),
        Step("L-Begin", 1),
        Step("L-Finish", 1),
        Step("O-Insert", 2, insert=pushes),
        Step("L-Begin", 2),
        Step("L-Iter", 2),
        Step("L-Finish", 2),
    ):
        walked = _apply(walked, step)
    assert held(walked) == ("a", "b")

    for step in (Step("O-Retire", 2), Step("L-Leave", 2), Step("L-Unload", 2)):
        walked = _apply(walked, step)
    assert held(walked) == ()


def test_a_forward_iteration_of_an_inverse_form_writes_nothing() -> None:
    """Definition 56 gives a forward iteration three forms, and an O-Retire or a restriction is
    none of them: run forward, a "retire" stage would write another fiber's `τ`, which Lemma
    59(5) gives to an O-Retire alone, and a "restrict" would withdraw a binding with no inverse
    that puts it back."""
    for stage in (Stage("retire", uid=1), Stage("restrict", key=DB)):
        state = _state(
            {
                1: _row(),
                2: _row(
                    provide=(DB,),
                    state=FiberState.LOADING,
                    remaining=(stage,),
                    table=_table(_impl(DB, "pg", 2)),
                    committed=frozendict(),
                ),
            }
        )
        after = _apply(state, Step("L-Finish", 2))
        assert after.fibers[1] == state.fibers[1], f"{stage.kind} wrote another fiber"
        assert after.fibers[2].table == state.fibers[2].table, f"{stage.kind} withdrew a binding"
        assert after.fibers[2].accumulator == ()


def test_a_refused_instantiation_is_not_a_deadlock() -> None:
    """Theorem 73(1): a state that is not quiet offers a lifecycle step. An instantiation whose
    O-Insert the premises refuse does not yield, so no forward rule applies to the fiber
    holding it; the raise is the iteration's own (the shell's `Context.use` raises there), so
    `enabled` offers §4.4's route for it."""
    state = _state(
        {
            1: _row(
                provide=(DB,),
                state=FiberState.ACTIVE,
                table=_table(_impl(DB, "pg", 1)),
                committed=frozendict(),
            ),
            2: _row(
                state=FiberState.LOADING,
                remaining=(Stage("instantiate", spec=Spec(provide=frozenset({DB})), uid=9),),
                committed=frozendict(),
            ),
        }
    )
    assert not quiet(state)
    (offered,) = enabled(state)
    assert (offered.rule, offered.uid) == ("L-Divert-Fail", 2)
    walked = _apply(state, offered)
    (unload,) = enabled(walked)
    walked = _apply(walked, unload)
    assert quiet(walked) and enabled(walked) == ()
    assert walked.fibers[2].outcome is offered.error


# --- R-C: the context field a calculus binding carries ---------------------------------------


def test_a_calculus_binding_names_no_context() -> None:
    """R-C fixes `Impl.ctx: ContextLike`, and §4.1 models a binding as a value in a table.

    So the binding a rule installs has to carry *something* at that field, and this module's
    answer is a context whose every member raises: a reader that reaches through a calculus
    binding for a context learns so at the call rather than through a silently empty answer.
    Asserted through the public surface — `apply_step`, then `sigma` — because `Impl` is the
    only thing that hands the value out.
    """
    state = _state({1: _row(provide=(DB,), apply=(Stage("provide", key=DB, value="pg"),))})
    state = _apply(state, Step("L-Begin", 1))
    state = _apply(state, Step("L-Finish", 1))
    (impl,) = sigma(state).values()
    assert impl.value == "pg"

    # Each `match` names its own member, so a refusal wired to the wrong message fails here
    # rather than passing on a shared substring.
    ctx = impl.ctx
    with pytest.raises(NotImplementedError, match="names no fiber through one"):
        _ = ctx.fiber
    with pytest.raises(NotImplementedError, match="carries no runtime"):
        _ = ctx.host
    with pytest.raises(NotImplementedError, match="resolve an access through"):
        ctx[DB]
    with pytest.raises(NotImplementedError, match=r"arm an effect \(boot\) on"):
        ctx.effect(lambda: None, label="boot")
    with pytest.raises(NotImplementedError, match="carries no delimiters"):
        ctx.tag(DB)
    with pytest.raises(NotImplementedError, match="no realm table"):
        ctx.realms(frozenset({DB}))
    with pytest.raises(NotImplementedError, match="derive a child from"):
        ctx.derive_for(FakeFiber(name="reader"))

    # The name the binding points at answers with that same void, rather than with a context of
    # its own: `π` in §4.1 is a uid in `Row.parent`, and `fiber.ctx` is Algorithm 7 Line 7's
    # dereference, which belongs to the shell.
    assert impl.fiber.ctx is ctx
    assert impl.fiber.parent is ctx
