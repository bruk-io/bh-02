"""`drive` and `step_through`: one `ℑΓ` driven with no registry, no tasks and no lifecycle, and
`Driven.revert` applying the collected inverses in LIFO order (DESIGN.md §1.16, §4's row for
this file).

Every async test bounds its own wait with `asyncio.timeout`, per the task's mechanics: nothing
here should ever hang, and a real hang should fail loudly rather than block the run.

Three groups of tests have a shape worth naming, because each one is pinned against a way the
seam could pass while the real `Runtime` fails:

- the seam's **unsimulated surface** (`ctx.effect`, `ctx.host`) raises, so a component that
  needs a real runtime cannot go green here;
- the seam's **shared cells** (`fiber.dispose` is the accumulator `drive` collects from,
  `fiber.committed` is the view `ctx[key]` reads) are asserted to be the one slot each, which
  is §1.10a's identity claim at this scale;
- the seam's **returned values** (`ctx.set` → a `Dispose`, `ctx.use` → a `FiberLike`) are
  asserted to have the shape the real `Context` returns, so a component that keeps either
  handle behaves the same in both.
"""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from typing import Any

import pytest
from libs.cordis.tests.conftest import CACHE, DB, LEFT, RIGHT, Ledger, ToyConfigFactory

from cordis import (
    AlreadyProvided,
    Component,
    Effect,
    FiberState,
    InactiveAccess,
    Inverse,
    Key,
    RecoveryFailed,
    UndeclaredAccess,
    UndeclaredProvision,
    Update,
    component,
)
from cordis.testing import Driven, drive, step_through

_TIMEOUT = 5.0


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

    `cordis_catalogue.py`'s own `_toy` carries the full explanation: mypy solves a generic
    function's type variables at the *outer* call, and `component(inject=...)` used directly
    as a two-step decorator fixes `C` before it ever sees the decorated function, which is
    exactly the `Component[Never]` this file's components would otherwise type-check as.
    Taking `apply` as an argument puts `C` where mypy solves it from `apply`'s own `config`
    annotation — and, measured here, mypy only propagates that solution through the chained
    `component(...)( apply )` call when at least one of `component`'s own keyword arguments is
    itself typed in terms of `C` (`update: Update[C] | None`); `inject`/`provide` alone, neither
    of which mentions `C`, leave the inner call's own type parameter unconstrained and it
    collapses to `Never`. Passed through unused by every caller below, but load-bearing.
    """
    return component(inject=inject, provide=provide, name=name, update=update)(apply)


def _render(value: str, metadata: str) -> str:
    """A key's `view`: `σ(k)(d(k) ⊕_k ι(k))` for a key whose metadata is a plain string."""
    return f"{value}@{metadata}"


VIEWED: Key[str, str] = Key("drive-viewed", view=_render)
"""A key that declares a `view`, which no key in `conftest.TOY_KEYS` does (OD-5).

It is a **fresh name**, not a near-duplicate of a toy key: `Key` equality is by `name` while
`own_realm` is per object (§1.2), so reusing a toy name here would compare equal to that key
and still resolve to a second store slot."""


# --- small local components, written for this file's own tests -----------------------------
# The shared catalogue (`cordis_catalogue.py`) is reused below wherever its components fit
# drive's scope (a read-only consumer, a `ctx.set` provider, the one `ctx.use` caller); the
# ones defined here exist only to pin behaviour the catalogue has no fixture for.


async def test_drive_pre_binds_the_named_key_and_collects_the_yielded_inverse() -> None:
    seen: list[object] = []

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse]:
        value = ctx[DB]

        def release() -> None:
            seen.append(value)

        yield release

    _reads_db = _toy(_apply, inject=(DB,))

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_reads_db, None, db="db-value")

    assert driven.raised is None
    assert len(driven.inverses) == 1
    assert driven.bound == {DB: "db-value"}
    assert driven.used == ()
    driven.inverses[0]()
    assert seen == ["db-value"]


async def test_drive_rejects_a_pre_bound_name_the_component_does_not_declare() -> None:
    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        yield None

    _reads_db = _toy(_apply, inject=(DB,))

    with pytest.raises(TypeError, match="does not declare"):
        async with asyncio.timeout(_TIMEOUT):
            await drive(_reads_db, None, nonsense="whatever")


async def test_drive_raises_undeclared_access_for_a_key_outside_inject() -> None:
    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        _ = ctx[DB]
        yield None

    _reads_undeclared = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_reads_undeclared, None)

    assert isinstance(driven.raised, UndeclaredAccess)
    assert driven.inverses == ()


async def test_drive_raises_inactive_access_for_an_unbound_declared_key() -> None:
    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        _ = ctx[DB]
        yield None

    _reads_unbound = _toy(_apply, inject=(DB,))

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_reads_unbound, None)  # DB declared but never pre-bound

    assert isinstance(driven.raised, InactiveAccess)


async def test_drive_applies_the_keys_view_at_access_time() -> None:
    seen: list[str] = []

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        seen.append(ctx[VIEWED])
        yield None

    _reads_viewed = _toy(_apply, inject={VIEWED: "declared-meta"})

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_reads_viewed, None, **{"drive-viewed": "raw"})

    assert driven.raised is None
    # OD-5: the *stored* value is "raw"; what Algorithm 6 hands the component is
    # `σ(k)(d(k) ⊕_k ι(k))`, with `ι` empty here and `d(k)` read off the component's `inject`.
    assert seen == ["raw@declared-meta"]


async def test_drive_takes_the_view_from_the_bound_key_not_the_one_read_with() -> None:
    """Definition 27: `k` fixes `σ(k)`. A component reading with a `Key` of its own under that
    name gets the same access function, as it does on a real `Runtime`."""
    seen: list[str] = []
    plain: Key[str] = Key(VIEWED.name)

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        seen.append(ctx[plain])
        yield None

    _reads_viewed = _toy(_apply, inject={VIEWED: "declared-meta"})

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_reads_viewed, None, **{"drive-viewed": "raw"})

    assert driven.raised is None
    assert seen == ["raw@declared-meta"]


async def test_the_fibers_accumulator_and_view_are_the_ones_drive_collects_from() -> None:
    """§1.10a's identity claim at this scale: one accumulator, one view, no second copy."""
    seen: dict[str, Any] = {}

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse]:
        committed = ctx.fiber.committed
        seen["view"] = None if committed is None else committed[DB].value
        seen["dispose"] = ctx.fiber.dispose

        def release() -> None:
            return None

        yield release

    _reads_db = _toy(_apply, inject=(DB,))

    async with asyncio.timeout(_TIMEOUT):
        # Annotated, because `Driven` is §1.16's public return type and a caller writing a
        # fixture or a helper around `drive` names it: the annotation is the use that keeps it
        # public rather than an allow-list entry (`over-exposed-module-symbol`).
        driven: Driven = await drive(_reads_db, None, db="db-value")

    assert seen["view"] == "db-value"
    assert driven.inverses != ()
    # The same tuple, not an equal one: a push through `ctx.fiber.dispose` cannot be stranded
    # and `Driven.inverses` cannot be a stale copy.
    assert seen["dispose"].chain is driven.inverses


# --- the surface the seam deliberately does not simulate ------------------------------------


async def test_drive_refuses_a_nested_ctx_effect_rather_than_dropping_it() -> None:
    """A silently-swallowed `ctx.effect` would install nothing, yield nothing and stay green."""

    def _installs() -> Inverse:
        def undo() -> None:
            return None

        return undo

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        ctx.effect(_installs, label="background")
        yield None

    _arms_an_effect = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_arms_an_effect, None)

    assert isinstance(driven.raised, NotImplementedError)
    assert "ctx.effect" in str(driven.raised)
    assert "(background)" in str(driven.raised)
    assert driven.inverses == ()


async def test_drive_refuses_ctx_host() -> None:
    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        _ = ctx.host
        yield None

    _reaches_the_registry = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_reaches_the_registry, None)

    assert isinstance(driven.raised, RuntimeError)
    assert "ctx.host" in str(driven.raised)


async def test_drive_refuses_ctx_fiber_parent() -> None:
    """§1.16: `fiber.parent` raises, because `drive` instantiates the fiber on nothing.

    `π` is the context a fiber was instantiated *on* (Algorithm 4 Line 8). This seam runs no
    Algorithm 4, so answering with anything — the driven fiber's own context, or an inert null
    — would let a component that walks up its parent chain pass here and fail against a real
    `Runtime`, which is the one failure mode §1.16 forbids.
    """

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        _ = ctx.fiber.parent
        yield None

    _walks_up = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_walks_up, None)

    assert isinstance(driven.raised, NotImplementedError)
    assert "parent" in str(driven.raised)
    assert driven.inverses == ()


async def test_drive_refuses_derive_for() -> None:
    """§1.16: `derive_for` raises — the seam derives no realization for a second fiber.

    Algorithm 4 Line 8's `π ↦ ctx` is what `derive_for` is, and `ctx.use` here records the
    component and instantiates nothing, so there is no fiber whose context could be derived.
    """

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        ctx.derive_for(ctx.fiber)
        yield None

    _derives_a_child_context = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_derives_a_child_context, None)

    assert isinstance(driven.raised, NotImplementedError)
    assert "instantiates nothing" in str(driven.raised)
    assert driven.inverses == ()


# --- exercising the shared catalogue, where its components fit drive's scope ----------------


async def test_drive_runs_a_provider_and_orders_its_set_before_its_own_yield(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    from libs.cordis.tests import cordis_catalogue

    provide_db = next(c for c in cordis_catalogue.CONFLUENT if c.name == "provide_db")

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(provide_db, toy_config("provide_db"))

    assert driven.raised is None
    # one inverse from the component's own yield, one from ctx.set's internal unset (R-A:
    # the component's own release was folded LAST, so it reverts FIRST).
    assert len(driven.inverses) == 2
    assert ledger.live("provide_db") == 1

    # Pin which inverse is which, not just the count. Index 0 is the component's own release —
    # the only inverse that touches the ledger — and index 1 is the closure `ctx.set` pushed,
    # identified by where it was created rather than by what calling it fails to do.
    driven.inverses[0]()
    assert ledger.live("provide_db") == 0
    assert driven.inverses[1].__qualname__.endswith("set.<locals>.unset")


async def test_drive_runs_a_chained_consumer_that_both_reads_and_sets(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    from libs.cordis.tests import cordis_catalogue

    cache_from_db = next(c for c in cordis_catalogue.CONFLUENT if c.name == "cache_from_db")

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(cache_from_db, toy_config("cache_from_db"), db="seeded")

    assert driven.raised is None
    assert driven.bound == {DB: "seeded"}
    # its own release plus the unset for the CACHE it provided, both on one chain
    assert len(driven.inverses) == 2
    assert ledger.live("cache_from_db") == 1

    async with asyncio.timeout(_TIMEOUT):
        await driven.revert()

    assert ledger.live("cache_from_db") == 0


async def test_drive_delivers_the_config_a_conditional_provision_reads(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """Algorithm 4 Line 9: `config` is folded into `e` and the component reads it."""
    from libs.cordis.tests import cordis_catalogue

    maybe_log = next(c for c in cordis_catalogue.PARTIAL if c.name == "maybe_provide_log")

    async with asyncio.timeout(_TIMEOUT):
        provided = await drive(maybe_log, toy_config("maybe_provide_log", flag=True))
        withheld = await drive(maybe_log, toy_config("maybe_provide_log", flag=False))

    assert provided.raised is None and withheld.raised is None
    # flag=True installs LOG, so its chain carries the unset as well as the release
    assert len(provided.inverses) == 2
    assert len(withheld.inverses) == 1
    assert ledger.live("maybe_provide_log") == 2


async def test_drive_runs_a_cycle_half_whose_environment_is_satisfied_by_hand(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """The one claim outside §1.16/§5 that the design makes about `drive`.

    `cordis_catalogue._right_from_left`: the `≺` cycle's two halves never load in a real
    composition (§6.5 — both sit INACTIVE for ever), so their effect functions are dead code
    there and "written out so the component is a real `ℑΓ` that `drive` ... can exercise in
    isolation, where the environment can be satisfied by hand and the body does run."
    """
    from libs.cordis.tests import cordis_catalogue

    left_from_right = next(c for c in cordis_catalogue.CYCLE if c.name == "left_from_right")

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(left_from_right, toy_config("left_from_right"), right="r")

    assert driven.raised is None
    assert driven.bound == {RIGHT: "r"}
    # it read RIGHT and provided LEFT: its own release plus the unset for LEFT
    assert len(driven.inverses) == 2
    assert ledger.live("left_from_right") == 1
    assert LEFT not in driven.bound

    async with asyncio.timeout(_TIMEOUT):
        await driven.revert()

    assert ledger.live("left_from_right") == 0


async def test_drive_double_set_on_one_key_refuses_as_already_provided() -> None:
    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        ctx.set(DB, "first")
        ctx.set(DB, "second")
        yield None

    _sets_twice = _toy(_apply, provide=(DB,))

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_sets_twice, None)

    assert isinstance(driven.raised, AlreadyProvided)
    # the first set's inverse is still there: a refused second set does not strand the first
    assert len(driven.inverses) == 1


async def test_drive_set_outside_provide_refuses_and_names_the_fiber() -> None:
    """Definition 48's `dom(σ_n) ⊆ p_n`. `plan_set` cannot name the fiber (§1.4), so the
    caller owes the error its identity — the same obligation the real `Context.set` carries."""

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        ctx.set(CACHE, "undeclared")
        yield None

    _sets_undeclared = _toy(_apply, name="sets-undeclared")

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_sets_undeclared, None)

    assert isinstance(driven.raised, UndeclaredProvision)
    assert driven.raised.fiber is not None
    assert getattr(driven.raised.fiber, "name", None) == "sets-undeclared"
    assert "sets-undeclared" in str(driven.raised)
    assert driven.inverses == ()


async def test_the_dispose_ctx_set_returns_withdraws_the_binding() -> None:
    """The real `ctx.set` returns a `Dispose`; a component that awaits it frees the realm.

    Without the withdrawal the second `set` is the refused double-set of the test above, so
    this asserting `raised is None` *is* the proof that the handle did something."""

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        dispose = ctx.set(DB, "first")
        await dispose()
        ctx.set(DB, "second")
        yield None

    _sets_disposes_sets = _toy(_apply, provide=(DB,))

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_sets_disposes_sets, None)

    assert driven.raised is None
    assert len(driven.inverses) == 2


async def test_drive_records_what_ctx_use_asked_for_and_runs_none_of_algorithm_4(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    from libs.cordis.tests import cordis_catalogue

    parent = next(c for c in cordis_catalogue.CONFLUENT if c.name == "self_instantiating_parent")

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(parent, toy_config("parent"))

    assert driven.raised is None
    assert len(driven.used) == 1
    assert driven.used[0].name == "child_noop"
    # The child's effect function never ran at all, which `live("parent/child") == 0` would
    # also say of a name the ledger never saw: assert the whole ledger instead.
    assert ledger.acquired == Counter({"parent": 1})
    assert ledger.released == Counter()


async def test_the_row_ctx_use_returns_is_detached() -> None:
    seen: dict[str, Any] = {}

    async def _child(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        seen["child-ran"] = True
        yield None

    _CHILD = _toy(_child, name="drive-child")

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse | None]:
        seen["parent-uid"] = ctx.fiber.uid
        seen["row"] = ctx.use(_CHILD, None)
        yield None

    _parent = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_parent, None)

    assert driven.raised is None
    assert driven.used == (_CHILD,)
    row = seen["row"]
    assert row.name == "drive-child"
    assert row.state is FiberState.INACTIVE  # nothing refreshed it
    assert row.uid != seen["parent-uid"]  # a uid of its own, so no unset guard confuses the two
    assert "child-ran" not in seen  # its apply was never bound, let alone driven
    with pytest.raises(AssertionError, match="no ctx"):
        _ = row.ctx


async def test_drive_catches_the_second_iteration_raise_and_keeps_the_partial_chain(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    from libs.cordis.tests import cordis_catalogue

    raises_second = next(c for c in cordis_catalogue.FAILING if c.name == "raises_on_second_iteration")

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(raises_second, toy_config("raises_on_second_iteration"))

    assert isinstance(driven.raised, RuntimeError)
    # Corollary 69 along the Failure route: the first step's release is still collected
    assert len(driven.inverses) == 1
    assert ledger.live("raises_on_second_iteration") == 1

    async with asyncio.timeout(_TIMEOUT):
        await driven.revert()

    assert ledger.live("raises_on_second_iteration") == 0


async def test_drive_unwinds_what_it_installed_when_it_is_cancelled() -> None:
    """A cancellation destroys `drive`'s return value, which is the chain's only channel out.

    `execute` re-raises a `CancelledError` (OD-6) and returns every other raise, so this is the
    one path where a `Driven` is never built — and without the unwind every inverse the
    completed iterations produced would be unrevertible for good, the one thing OD-6 forbids.
    """
    released: list[str] = []
    installed = asyncio.Event()
    never = asyncio.Event()

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse]:
        def release() -> None:
            released.append("released")

        yield release
        installed.set()
        await never.wait()

    _hangs_after_installing = _toy(_apply)

    task = asyncio.create_task(drive(_hangs_after_installing, None))
    async with asyncio.timeout(_TIMEOUT):
        await installed.wait()
    assert released == []  # still installed: the inverse is in the chain, not applied

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(_TIMEOUT):
            await task

    assert released == ["released"]


# --- revert: LIFO, and sequential even across a mix of sync and awaitable inverses ----------


async def test_revert_is_lifo_across_a_mix_of_sync_and_awaitable_inverses() -> None:
    order: list[str] = []

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse]:
        def sync_one() -> None:
            order.append("one")

        async def async_two() -> None:
            await asyncio.sleep(0)
            order.append("two")

        def sync_three() -> None:
            order.append("three")

        yield sync_one
        yield async_two
        yield sync_three

    _three_step = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_three_step, None)

    assert len(driven.inverses) == 3

    async with asyncio.timeout(_TIMEOUT):
        await driven.revert()

    # LIFO: the last-yielded inverse (three) runs first, the first-yielded (one) runs last.
    # A `gather`-based unwind would not reproduce this order.
    assert order == ["three", "two", "one"]


async def test_driven_inverses_are_newest_first_so_revert_is_plain_lifo() -> None:
    def first() -> None:
        return None

    def second() -> None:
        return None

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse]:
        yield first
        yield second

    _two_step = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_two_step, None)

    # `effects.fold` prepends (R-A): the inverse yielded LAST sits at index 0.
    assert driven.inverses == (second, first)


async def test_revert_runs_every_inverse_behind_a_raising_one() -> None:
    ran: list[str] = []

    async def _apply(ctx: Any, config: None) -> AsyncIterator[Inverse]:
        def good() -> None:
            ran.append("good")

        def bad() -> None:
            raise RuntimeError("refuses to release")

        yield good
        yield bad

    _one_bad_inverse = _toy(_apply)

    async with asyncio.timeout(_TIMEOUT):
        driven = await drive(_one_bad_inverse, None)

    with pytest.raises(RecoveryFailed):
        async with asyncio.timeout(_TIMEOUT):
            await driven.revert()

    assert ran == ["good"]


# --- step_through: the two synchronous shapes only -------------------------------------------


def test_step_through_steps_a_sync_generator_one_at_a_time() -> None:
    def tagged(tag: str) -> Inverse:
        def inverse() -> None:
            return None

        inverse.__name__ = tag
        return inverse

    def effect() -> Iterator[Inverse | None]:
        yield tagged("a")
        yield tagged("b")
        yield None

    stepped = list(step_through(effect()))
    assert [getattr(s, "__name__", None) for s in stepped] == ["a", "b", None]


def test_step_through_stops_at_each_boundary_and_runs_nothing_ahead_of_the_first() -> None:
    """The `Maybe(ℑ)` granularity: one `next` advances the body by exactly one step."""
    log: list[str] = []

    def one() -> None:
        return None

    def two() -> None:
        return None

    def effect() -> Iterator[Inverse | None]:
        log.append("before-first")
        yield one
        log.append("between")
        yield two
        log.append("after-last")

    steps = step_through(effect())
    assert log == []  # nothing of the body has run yet

    assert next(steps) is one
    assert log == ["before-first"]

    assert next(steps) is two
    assert log == ["before-first", "between"]

    with pytest.raises(StopIteration):
        next(steps)
    assert log == ["before-first", "between", "after-last"]


def test_step_through_treats_a_bare_value_as_one_step() -> None:
    def inverse() -> None:
        return None

    assert list(step_through(inverse)) == [inverse]
    assert list(step_through(None)) == [None]


def test_step_through_refuses_the_async_shapes_at_the_call_not_at_the_first_step() -> None:
    async def aiter_effect() -> AsyncIterator[Inverse | None]:
        yield None

    agen = aiter_effect()
    with pytest.raises(TypeError, match="needs an `await`"):
        step_through(agen)  # the call itself refuses: no iterator is handed back

    async def coroutine_effect() -> None:
        return None

    coro = coroutine_effect()
    try:
        with pytest.raises(TypeError, match="needs an `await`"):
            step_through(coro)
    finally:
        coro.close()  # never awaited, since step_through refuses it before that point
