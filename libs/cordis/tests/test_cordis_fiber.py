"""Definition 49's fresh tuple, the monotone `retire`, `__await__` following the inertia chain
under `asyncio.shield` rather than the handle it first saw, and the `failed` view - all
against `conftest`'s `FakeHost`, with no registry.

Every test here drives the real `cordis.fiber.Fiber`. `FakeHost` is a double for
`model.HostLike` and nothing else: it decides nothing, so `test_retire_*` asserts on *what the
fiber asked the runtime to do* (`("refresh", uid)` in `host.calls`), which is the only thing
`Fiber.retire` is - the decision behind it is `decisions.target_view`, tested in
`test_cordis_decisions.py`, and the transition it leads to is `Runtime.divert`, tested in
`test_cordis_lifecycle.py`.

The inertia chain is driven **by hand**: each test writes the tasks into `fiber.inertia` the
way Algorithm 5 Lines 8, 11, 23 and 34 do, so `__await__`'s two claims - it follows a
replacement handle, and a shield per waiter per turn - are tested here, one wave before
`registry.py` exists. §4.1 names `test_await_follows_the_chain` twice, once for this unit and
once for U13's end-to-end row; the mechanism is pinned here under that name and U13's row is
the same claim over the real `Runtime`.

Several tests carry no §4.1 row of their own. Four are worth naming, because each pins
something §2.5 or §1.10b needs from this module and nothing else in the suite reaches:

- `test_retire_writes_retired_before_it_refreshes`: `target_view`'s first line is
  `if retired: return NoTarget`, so a `refresh` issued before the write recomputes the live
  target of a fiber that still reads as un-retired and O-Retire does nothing at all. A host
  recording only `("refresh", uid)` cannot tell the two orders apart, which is why this one
  uses a host that records `τ` as `refresh` sees it.

- `test_a_failing_transition_reaches_its_waiter` and
  `test_a_cancelled_transition_reaches_its_waiter`: §2.5's Line-25 drain is
  `gather(..., return_exceptions=True)` followed by a block that re-raises a `CancelledError`
  at the end of `unload` and records anything else as a `"recovery"` outcome. Both arms are
  dead code unless a dependent's `__await__` *propagates*, so swallowing here would silently
  delete §4.4's recovery-failure route and `shutdown`'s cancel-after-grace report.
- `test_fibers_survive_the_line_25_drain_shape`: Line 25 gathers the **fibers** `notify`
  returned, so a `Fiber` has to be hashable (`notify` hands back a `frozenset`) and has to
  survive `asyncio.ensure_future`, which wraps it as a bare `Awaitable` - neither a coroutine
  nor a future. Nothing else in the suite reaches `Fiber` through `gather`.
- `test_the_only_public_operation_is_o_retire`: §1.10b's "there is deliberately no API that
  writes `retired` back". `retired` is a plain settable attribute by `FiberLike`, so
  monotonicity is a claim about the *surface*, not about the field; asserting the surface is
  what can hold.
"""

import asyncio
from collections.abc import Coroutine
from typing import Any

import pytest
from libs.cordis.tests.conftest import CACHE, DB, LOG, FakeContext, FakeFiber, FakeHost

from cordis.effects import EMPTY
from cordis.fiber import Fiber
from cordis.keys import Key, NoTarget
from cordis.model import ContextLike, FiberLike, FiberState, Target

TIMEOUT = 5.0
"""Every await in this file is bounded, so a wrong implementation fails rather than hangs."""


def _root(host: FakeHost) -> FakeContext:
    """A context to instantiate on: O-Insert's `π ∈ dom(F_γ) ∪ {root}`, as a double."""
    row = FakeFiber(uid=host.fresh_uid(), name="root")
    ctx = FakeContext(host, row)
    row.own_ctx = ctx
    row.own_parent = ctx
    host.registry[row.uid] = row
    return ctx


def _line_7(
    host: FakeHost,
    parent: ContextLike,
    /,
    *,
    name: str = "toy",
    inject: frozendict[Key[Any, Any], Any] | None = None,
    provide: frozenset[Key[Any, Any]] = frozenset(),
) -> Fiber:
    """Algorithm 4 **Line 7** alone: the fresh tuple, with no derived context yet.

    The uid comes from the host, as `Runtime.instantiate` draws it.
    """
    return Fiber(
        uid=host.fresh_uid(),
        inject=inject if inject is not None else frozendict(),
        provide=provide,
        name=name,
        parent=parent,
    )


def _new(
    host: FakeHost,
    parent: ContextLike,
    /,
    *,
    name: str = "toy",
    inject: frozendict[Key[Any, Any], Any] | None = None,
    provide: frozenset[Key[Any, Any]] = frozenset(),
) -> Fiber:
    """Algorithm 4 **Lines 7-8**, the pair `Runtime.instantiate` performs before Line 9."""
    fiber = _line_7(host, parent, name=name, inject=inject, provide=provide)
    fiber.ctx = parent.derive_for(fiber)
    return fiber


def _task[T](coro: Coroutine[Any, Any, T], /) -> asyncio.Task[T]:
    """A transition handle, the way Algorithm 5's `create_task` lines make one."""
    return asyncio.get_running_loop().create_task(coro)


class _RetireWatcher(FakeHost):
    """A `FakeHost` that records `τ` **as `refresh` sees it**.

    `Fiber.retire` writes `retired` and then calls `refresh`, and that order is load-bearing:
    `refresh` recomputes `decisions.target_view`, which reads `τ`. A fiber refreshed before the
    write is recomputed as a live fiber and re-entered, which is the opposite of O-Retire. A
    host that records only the uid cannot tell the two orders apart, which is what this adds.
    """

    def __init__(self) -> None:
        super().__init__()
        self.retired_at_refresh: list[bool] = []

    def refresh(self, fiber: FiberLike, /) -> None:
        """Record `τ` at the moment of the call, then record the call itself."""
        self.retired_at_refresh.append(fiber.retired)
        super().refresh(fiber)


# =====================================================================================
# Definition 49: the fresh tuple
# =====================================================================================


def test_fresh_fiber_fields(host: FakeHost) -> None:
    """Def 49: `⟨d, p, e, π, ∅, ⊥, Inactive⟩`, with `outcome=None`, `origin="none"` and an
    empty `Accumulator` at epoch 0.

    Algorithm 4 does not spell the initialization out; `refresh`'s Line 3 comparison is only
    correct if a fresh fiber's `target` is already the ⊥ sentinel, which is why every one of
    these is asserted rather than left to `Runtime.instantiate`.
    """
    parent = _root(host)
    inject: frozendict[Key[Any, Any], Any] = frozendict({DB: None, LOG: None})
    provide: frozenset[Key[Any, Any]] = frozenset({CACHE})

    fiber = Fiber(uid=7, inject=inject, provide=provide, name="toy", parent=parent)

    assert fiber.uid == 7
    assert fiber.inject == inject
    assert fiber.provide == provide
    assert fiber.name == "toy"
    assert fiber.parent is parent
    assert fiber.state is FiberState.INACTIVE
    assert fiber.target is NoTarget
    assert fiber.committed is None
    assert fiber.dispose.chain == EMPTY
    assert fiber.dispose.epoch == 0
    assert fiber.inertia is None
    assert fiber.outcome is None
    assert fiber.origin == "none"
    assert fiber.retired is False
    assert fiber.failed is False


def test_fresh_target_is_the_sentinel_and_not_an_empty_map(host: FakeHost) -> None:
    """R-D: ⊥ is a sentinel, so a component with no dependencies is distinguishable from one
    whose target is the empty map.

    `frozendict()` is falsy but is a *real* target (Definition 53), so the two must not be
    conflated at the one place the comparison starts.
    """
    fiber = _new(host, _root(host))
    target: Target | NoTarget = fiber.target
    empty: Target = frozendict()

    assert target is not empty
    assert target != empty
    assert target is NoTarget


def test_each_fiber_holds_its_own_accumulator(host: FakeHost) -> None:
    """§1.10b: one `Accumulator` cell per fiber - the slot `ctx.effect` writes and `unload`
    applies - so one fiber's tracked effects can never be withdrawn by another's teardown.
    """
    parent = _root(host)
    one = _new(host, parent, name="one")
    two = _new(host, parent, name="two")

    def inverse() -> None:
        return None

    one.dispose.push(inverse)

    assert one.dispose is not two.dispose
    assert one.dispose.chain == (inverse,)
    assert two.dispose.chain == EMPTY


def test_apply_raises_until_algorithm_4_line_9_binds_it(host: FakeHost) -> None:
    """A fiber whose `apply` was never bound has no component behind it.

    `Fiber.__init__` takes no `apply` (Line 9 binds it against `fiber.ctx`, which does not
    exist until Line 8), so the initial value is this module's choice: it **raises**, rather
    than installing nothing, because a fiber that reached ACTIVE having provided none of `p`
    would fail Definition 76's totality silently. The raise routes it through §4.4's Failure
    path instead, where the outcome names the omission.
    """
    fiber = _new(host, _root(host))

    with pytest.raises(AssertionError, match="apply"):
        fiber.apply()

    def bound() -> None:
        return None

    fiber.apply = bound  # Algorithm 4 Line 9, which is `Runtime.instantiate`'s write

    assert fiber.apply is bound


def test_ctx_is_written_by_algorithm_4_line_8(host: FakeHost) -> None:
    """Algorithm 4 Line 8: `fiber.ctx = on.derive_for(fiber)`, written once and reused.

    §1.10a prints that line as an assignment `Runtime.instantiate` makes, so `ctx` is settable
    on the concrete `Fiber` even though `FiberLike.ctx` is a read-only property: a read-only
    protocol property is satisfied by a settable one, and only an assignment made *through the
    protocol type* is refused. Before the write the fiber is between Lines 7 and 9, which is
    `instantiate`'s own window and nobody else's - reading it there says which line is missing
    rather than answering with a context no rule produced.
    """
    parent = _root(host)
    fiber = _line_7(host, parent)

    with pytest.raises(AssertionError, match="Line 8"):
        assert fiber.ctx.fiber is fiber

    fiber.ctx = parent.derive_for(fiber)

    assert fiber.ctx is fiber.ctx
    assert fiber.ctx is not parent
    assert fiber.ctx.fiber is fiber
    assert fiber.ctx.host is host


def test_ctx_is_derived_once(host: FakeHost) -> None:
    """§1.10b: "built once at instantiation and reused", enforced rather than hoped for.

    The fiber's children hold the context derived from this one, and Algorithm 7 rewrites a
    live context's tables *in place* (eq. 64) for that reason, so a second derivation would
    hand them a sibling nothing ever wrote to. Re-scoping is `Runtime.rewrite_context` and
    replacement is a new `Fiber`, which is what the refusal says.
    """
    parent = _root(host)
    fiber = _new(host, parent)
    derived = fiber.ctx

    with pytest.raises(AssertionError, match="runs once"):
        fiber.ctx = parent.derive_for(fiber)

    assert fiber.ctx is derived


def test_a_root_marker_is_the_fiber_with_no_parent(host: FakeHost) -> None:
    """The shape `Runtime.root` builds, and the reason `parent` is `ContextLike | None`.

    A root `Fiber` whose `parent` is its own context cannot be built in any order - the context
    needs the fiber and the fiber would need the context - so the marker is the row with no
    `π`. `context.py`'s frame walk reads a parent it cannot reach as the end of the chain
    (`_parent_fiber` answers `None` for anything `fiber.parent` raises), which is what makes
    this the root of Algorithm 6 Line 6 with no root predicate on either protocol. The
    assertion below is that same read, spelled out: the walk's own two lines.
    """
    marker = Fiber(uid=0, inject=frozendict(), provide=frozenset(), name="<root>", parent=None)
    root = FakeContext(host, marker)
    marker.ctx = root  # `Runtime.root`'s own write, once the context exists

    with pytest.raises(AssertionError, match="root marker"):
        assert marker.parent.fiber is marker

    try:
        above: FiberLike | None = marker.parent.fiber
    except AssertionError:
        above = None
    assert above is None  # `_parent_fiber`'s answer: this row ends the chain

    assert marker.ctx is root
    assert marker.state is FiberState.INACTIVE
    marker.retire()  # the runtime is still reachable, through the context Line 8 wrote
    assert ("refresh", 0) in host.calls


def test_parent_is_fixed_at_construction(host: FakeHost) -> None:
    """`π` is a component of Definition 49's tuple and no rule rewrites it (Lemma 59).

    It is read-only for that reason: re-parenting a live fiber would move Algorithm 6's frame
    chain under the fiber's own children. Re-instantiation is the loader's revision composite,
    which builds a new `Fiber`.
    """
    parent = _root(host)
    other = _root(host)
    fiber = _new(host, parent)

    with pytest.raises(AttributeError):
        fiber.parent = other  # type: ignore[misc]  # the point: there is no setter

    assert fiber.parent is parent


def test_fiber_satisfies_fiber_like(host: FakeHost) -> None:
    """The structural match `model.FiberLike` asks for, checked by mypy on the annotation.

    The protocols are not `@runtime_checkable`, so an `isinstance` proves nothing. The trap
    this catches is `apply: Callback`: as a *dataclass field* it reads to mypy as a method and
    fails with "expected settable variable, got read-only attribute", taking the whole protocol
    with it - which is why `Fiber` is a plain class with an `__init__`.
    """
    row: FiberLike = _new(host, _root(host))

    assert row.retired is False
    assert row.state is FiberState.INACTIVE


# =====================================================================================
# R-G: the FAILED view
# =====================================================================================


def test_failed_is_the_outcome_view_and_not_a_state(host: FakeHost) -> None:
    """R-G: a failed fiber's `θ` is `Inactive`; the error is a separate `outcome` field.

    A fifth enum member parallel to INACTIVE would make a failed fiber unremovable by O-Remove,
    so §4.4's revision composite - failure's only exit - could never run.
    """
    fiber = _new(host, _root(host))
    assert fiber.failed is False

    fiber.state = FiberState.ACTIVE
    assert fiber.failed is False

    boom = RuntimeError("the second iteration refused")
    fiber.outcome = boom
    fiber.state = FiberState.INACTIVE

    assert fiber.failed is True
    assert fiber.outcome is boom
    assert fiber.state is FiberState.INACTIVE


def test_failed_does_not_read_the_origin(host: FakeHost) -> None:
    """`failed` is `outcome is not None` alone.

    `origin` is what withholds *re-entry* (`decide_refresh`'s `failed` argument is
    `origin == "iteration"`), and keeping the two apart is the whole purpose of `Origin`: a
    `"recovery"` failure must not withhold re-entry for ever from a fiber whose environment is
    healthy.
    """
    fiber = _new(host, _root(host))
    fiber.outcome = RuntimeError("an inverse raised while reverting")
    fiber.origin = "recovery"

    assert fiber.failed is True
    assert fiber.origin == "recovery"


# =====================================================================================
# O-Retire
# =====================================================================================


def test_retire_sets_retired_and_refreshes(host: FakeHost) -> None:
    """O-Retire: `τ_n ↦ ⊤`, then Algorithm 5's `refresh` - **not** `divert`.

    With `τ` set, `target_view` yields ⊥ anyway, so one path serves. `divert` is for §2.4's
    O-Retire *closure*, which passes ⊥ explicitly because it must not recompute.
    """
    fiber = _new(host, _root(host))

    fiber.retire()

    assert fiber.retired is True
    assert ("refresh", fiber.uid) in host.calls
    assert [call for call in host.calls if call[0] == "divert"] == []


def test_retire_writes_retired_before_it_refreshes() -> None:
    """The order inside O-Retire, which `("refresh", uid)` alone cannot see.

    `refresh` recomputes `decisions.target_view`, which reads `τ`: called before the write it
    would recompute the fiber as live and re-enter it. So `refresh` must see `retired is True`.
    """
    host = _RetireWatcher()
    fiber = _new(host, _root(host))

    fiber.retire()

    assert host.retired_at_refresh == [True]


def test_retire_writes_nothing_but_retired(host: FakeHost) -> None:
    """O-Retire writes `τ` and asks for a refresh; the lifecycle fields are Algorithm 5's own.

    In particular it does **not** write ⊥ itself: recomputing the target is `refresh`'s Line 2,
    and the ⊥ that is passed explicitly belongs to §2.4's O-Retire closure, through `divert`.
    """
    fiber = _new(host, _root(host))
    standing: Target = frozendict({DB: 1})
    fiber.state = FiberState.ACTIVE
    fiber.target = standing

    fiber.retire()

    assert fiber.state is FiberState.ACTIVE
    assert fiber.target is standing
    assert fiber.committed is None
    assert fiber.inertia is None
    assert fiber.outcome is None
    assert fiber.origin == "none"
    assert fiber.dispose.chain == EMPTY
    assert fiber.dispose.epoch == 0


@pytest.mark.parametrize("state", list(FiberState))
def test_retire_is_unconditional_on_state(host: FakeHost, state: FiberState) -> None:
    """Paper line 1757: O-Retire has no premise on `θ`, so every state retires and refreshes."""
    fiber = _new(host, _root(host))
    fiber.state = state
    already = len(host.calls)

    fiber.retire()

    assert fiber.retired is True
    assert ("refresh", fiber.uid) in host.calls[already:]
    assert fiber.state is state  # O-Retire writes `τ`; the state is the lifecycle rules' own


async def test_retire_is_monotone_across_every_public_member(host: FakeHost) -> None:
    """Lemma 59(5): `retired` is written once and never written back.

    Theorem 80 "rests on a fiber an accumulator retires staying retired", so re-enabling is the
    loader's revision composite building a **new** `Fiber`. Exercising the whole public surface
    of a retired fiber is what that claim means here; a second `retire()` still refreshes,
    because O-Retire is unconditional.
    """
    parent = _root(host)
    fiber = _new(host, parent)

    fiber.retire()
    assert fiber.retired is True

    async with asyncio.timeout(TIMEOUT):
        assert await fiber is fiber
    assert fiber.failed is False
    assert fiber.ctx.fiber is fiber
    assert fiber.parent is parent
    assert fiber.retired is True

    fiber.retire()

    assert fiber.retired is True
    assert [call for call in host.calls if call == ("refresh", fiber.uid)] == [
        ("refresh", fiber.uid),
        ("refresh", fiber.uid),
    ]


def test_the_only_public_operation_is_o_retire(host: FakeHost) -> None:
    """§1.10b: there is deliberately **no** API that writes `retired` back.

    `FiberLike` declares `retired` as a settable attribute, so the monotonicity claim cannot be
    about the field - `fiber.retired = False` is a plain write and the protocol requires it to
    be. It is about the *operations*: `Fiber` offers O-Retire and the bound `apply` a component
    put there, and nothing that re-enables, resets or un-retires. Re-enabling is the loader's
    revision composite, which builds a new `Fiber`.
    """
    fiber = _new(host, _root(host))

    callables = {name for name in dir(fiber) if not name.startswith("_") and callable(getattr(fiber, name))}

    assert callables == {"apply", "retire"}


# =====================================================================================
# Algorithm 5 Line 25's `f.await()`
# =====================================================================================


async def test_await_returns_at_once_when_settled(host: FakeHost) -> None:
    """A fiber with no transition in flight is already what Line 25 waits for."""
    fiber = _new(host, _root(host))

    async with asyncio.timeout(TIMEOUT):
        assert await fiber is fiber

    fiber.state = FiberState.ACTIVE

    async with asyncio.timeout(TIMEOUT):
        assert await fiber is fiber


async def test_await_waits_for_the_transition_in_flight(host: FakeHost) -> None:
    """Line 25: the wait ends when the dependent has settled, not when it was asked to."""
    fiber = _new(host, _root(host))
    fiber.state = FiberState.UNLOADING
    release = asyncio.Event()
    reverted: list[str] = []

    async def transition() -> None:
        await release.wait()
        reverted.append("inverse")
        fiber.state = FiberState.INACTIVE
        fiber.inertia = None

    fiber.inertia = _task(transition())

    async def wait_for() -> Fiber:
        return await fiber

    waiter = _task(wait_for())

    async with asyncio.timeout(TIMEOUT):
        await asyncio.sleep(0)
        assert not waiter.done()
        assert reverted == []
        release.set()
        assert await waiter is fiber

    assert reverted == ["inverse"]
    assert fiber.state is FiberState.INACTIVE


async def test_await_follows_the_chain(host: FakeHost) -> None:
    """§4.1: awaiting a chaining fiber does not return mid-reload.

    A dependent that chains unload→reload *replaces* `fiber.inertia` with a new task (Algorithm
    5 Line 34), so a wait on the handle it first saw would return while the dependent is
    mid-reload and let the provider run its inverses underneath it. The two handles are written
    here exactly as Lines 33-34 write them: from inside the finishing transition.
    """
    fiber = _new(host, _root(host))
    fiber.state = FiberState.UNLOADING
    seen: list[FiberState] = []

    async def reload_half() -> None:
        await asyncio.sleep(0)
        fiber.state = FiberState.ACTIVE
        fiber.inertia = None

    async def unload_half() -> None:
        await asyncio.sleep(0)
        # Lines 33-34, inside the finishing task: LOADING, and a *new* handle.
        fiber.state = FiberState.LOADING
        fiber.inertia = _task(reload_half())

    fiber.inertia = _task(unload_half())

    async def wait_for() -> None:
        settled = await fiber
        seen.append(settled.state)

    async with asyncio.timeout(TIMEOUT):
        await wait_for()

    assert seen == [FiberState.ACTIVE]
    assert fiber.inertia is None


async def test_cancelled_waiter_does_not_kill_the_transition(host: FakeHost) -> None:
    """Each turn awaits `asyncio.shield(inertia)`, so one cancelled waiter strands nothing.

    `Task.cancel` cancels the future its task is blocked on, so a bare `await inertia` would
    make a cancelled waiter cancel the transition itself (measured). Line 25's drain awaits
    *every* notified dependent, so without the shield one cancelled drain would tear down a
    transition the provider's own teardown depends on.
    """
    fiber = _new(host, _root(host))
    fiber.state = FiberState.UNLOADING
    release = asyncio.Event()
    reverted: list[str] = []

    async def transition() -> None:
        await release.wait()
        reverted.append("inverse")
        fiber.state = FiberState.INACTIVE
        fiber.inertia = None

    in_flight = _task(transition())
    fiber.inertia = in_flight

    async def wait_for() -> Fiber:
        return await fiber

    one = _task(wait_for())
    two = _task(wait_for())

    async with asyncio.timeout(TIMEOUT):
        await asyncio.sleep(0)  # both waiters reach their own shield
        one.cancel()
        with pytest.raises(asyncio.CancelledError):
            await one

        assert not in_flight.cancelled()
        assert not in_flight.done()

        release.set()
        assert await two is fiber

    assert reverted == ["inverse"]
    assert fiber.state is FiberState.INACTIVE


async def test_a_failing_transition_reaches_its_waiter(host: FakeHost) -> None:
    """§2.5's drain records "anything escaping a dependent's transition" as a `"recovery"`
    outcome, which is dead code unless `__await__` propagates the raise.

    The shape is `reload`'s own terminal handler: it writes UNLOADING, installs the chained
    `unload` as the **replacement** handle, and only then re-raises. So the waiter sees the
    error even though the fiber it was waiting for has a live transition again - which is what
    makes Line 25's classification, and not a second wait, the right answer there.
    """
    fiber = _new(host, _root(host))
    fiber.state = FiberState.UNLOADING
    recovered: list[str] = []

    async def chained_unload() -> None:
        recovered.append("inverse")
        fiber.state = FiberState.INACTIVE
        fiber.inertia = None

    async def transition() -> None:
        await asyncio.sleep(0)
        try:
            raise RuntimeError("an inverse refused while reverting")
        except RuntimeError:
            fiber.state = FiberState.UNLOADING
            fiber.inertia = _task(chained_unload())
            raise

    first = _task(transition())
    fiber.inertia = first

    with pytest.raises(RuntimeError, match="refused"):
        async with asyncio.timeout(TIMEOUT):
            await fiber

    assert fiber.inertia is not first
    async with asyncio.timeout(TIMEOUT):
        assert await fiber is fiber
    assert recovered == ["inverse"]


async def test_a_cancelled_transition_reaches_its_waiter(host: FakeHost) -> None:
    """`shutdown`'s cancel-after-grace cancels a transition still mid-step, and §2.5's drain
    classifies the `CancelledError` it collects from the dependent's `__await__` as the host's,
    re-raising it at the end of `unload`. The shield protects the *awaiting* side only: an
    inner cancellation still reaches every waiter.
    """
    fiber = _new(host, _root(host))
    fiber.state = FiberState.UNLOADING
    started = asyncio.Event()

    async def transition() -> None:
        started.set()
        await asyncio.Event().wait()

    in_flight = _task(transition())
    fiber.inertia = in_flight

    async def wait_for() -> Fiber:
        return await fiber

    # Two waiters, because Line 25's drain awaits *every* notified dependent: the shield's
    # asymmetry is that an inner cancellation reaches all of them while an outer one reaches
    # none of the others.
    one = _task(wait_for())
    two = _task(wait_for())

    async with asyncio.timeout(TIMEOUT):
        await started.wait()
        await asyncio.sleep(0)
        in_flight.cancel()
        with pytest.raises(asyncio.CancelledError):
            await one
        with pytest.raises(asyncio.CancelledError):
            await two

    assert in_flight.cancelled()


async def test_fibers_survive_the_line_25_drain_shape(host: FakeHost) -> None:
    """Line 25 is `await gather(*self.notify(...), return_exceptions=True)` over **fibers**.

    Two properties of this module that nothing else in the suite reaches: a `Fiber` is hashable
    (`notify` returns a `frozenset`), and it survives `asyncio.ensure_future`, which sees it as
    a bare `Awaitable` - neither a coroutine nor a future - and wraps it. With
    `return_exceptions=True` a failing dependent comes back *as a value*, which is what lets
    §2.5's classification block run at all instead of the drain leaving UNLOADING for ever.
    """
    parent = _root(host)
    settled = _new(host, parent, name="settled")
    in_flight = _new(host, parent, name="in-flight")
    failing = _new(host, parent, name="failing")

    assert len(frozenset((settled, in_flight, failing))) == 3

    async def finishes() -> None:
        await asyncio.sleep(0)
        in_flight.state = FiberState.INACTIVE
        in_flight.inertia = None

    async def refuses() -> None:
        await asyncio.sleep(0)
        failing.state = FiberState.INACTIVE
        failing.inertia = None
        raise RuntimeError("an inverse refused while reverting")

    in_flight.state = FiberState.UNLOADING
    in_flight.inertia = _task(finishes())
    failing.state = FiberState.UNLOADING
    failing.inertia = _task(refuses())

    async with asyncio.timeout(TIMEOUT):
        drained = await asyncio.gather(settled, in_flight, failing, return_exceptions=True)

    assert drained[0] is settled
    assert drained[1] is in_flight
    assert isinstance(drained[2], RuntimeError)
    assert in_flight.state is FiberState.INACTIVE
