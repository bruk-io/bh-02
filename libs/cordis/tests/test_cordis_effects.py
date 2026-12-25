"""§3.1: Definitions 1-18 and Theorems 4/7/10/11/13/14/15/16 over `cordis.effects` - the
four-way `read_callback` dispatch, `fold`'s LIFO prepend, `lifo`'s sequential iterative unwind
(2000 inverses, mixed sync and awaitable, a raising inverse grouped and a `CancelledError`
never collected), `composite`, the `Accumulator` cell and its epoch, and `compose_effects` as
Definition 9's monoid.

**Every theorem here is read at the port's own level, R-B (DESIGN.md §0), and asserted against
the exported functions.** R-B collapses `𝔈Γ`'s `(δ, g)` pair to `g` alone: Γ is the live,
mutable world a callback acts on, so a callback performs its effect and returns only its
inverse. The paper's constructions then have these realizations, and each test names the one it
drives:

- `φ` (Definition 2's accumulator) is a `Chain`, newest first - `Accumulator.chain`.
- `trackΓ(f, g)` (Definition 3) is performing the callback and then `fold`-ing (or
  `Accumulator.push`-ing) the inverse it returned.
- `recoverΓ` (Definition 6) is `lifo` / `composite` / `Accumulator.run`.
- `effectΓ` (Definition 12) is that same tracking read one level up: the accumulator the
  inverse composes onto is the cell `push` writes.
- `f ⋄ g` (Definition 9) is `compose_effects(f, g)`.
- `ηΓ` (Theorem 10's unit) is a `Callback` that performs nothing and returns `None`.
- `ℑΓ` (Definition 17) is a generator or async-generator callback, stepped by `advance`.

Two theorems have no *further* content at this level than the one assertion each test makes,
and the tests say which: Theorem 4 and Theorem 14 are both "the forward behaviour is the
effect's own, whatever inverse is recorded alongside it", which under R-B is the claim that
`fold`/`push` perform nothing and that the recorded inverse is the one the callback returned.
That is a real property of `fold` - a `fold` that awaited, called or wrapped its argument fails
these tests - and it is all the collapse leaves of a statement about `pr₁`.
"""

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

import pytest
from libs.cordis.tests.conftest import Ledger

from cordis.effects import (
    EMPTY,
    IDENTITY,
    Accumulator,
    Callback,
    Chain,
    Inverse,
    advance,
    compose_effects,
    composite,
    fold,
    lifo,
    read_callback,
    without,
)
from cordis.errors import DeadContext, RecoveryFailed

# =====================================================================================
# Γ under R-B: one live, mutable world; a `Callback` mutates it and returns its inverse.
# =====================================================================================


class World:
    """The live context the concrete effects act on: a number and a trace of what happened.

    `value` is what an inverse has to put back; `trace` is the order it happened in, which is
    what makes an ordering claim (LIFO, `g` before `f`) an assertion rather than an inference.
    """

    __slots__ = ("trace", "value")

    def __init__(self, value: int = 0) -> None:
        self.value = value
        self.trace: list[str] = []


def adds(world: World, amount: int, name: str, /, *, ledger: Ledger | None = None) -> Callback:
    """A `Callback` whose effect is `value += amount` and whose inverse is `value -= amount`.

    A *relative* inverse: `g ∘ f = id` at every state, which is Theorem 11(2)'s and Theorem
    15's "two-sided" hypothesis.
    """

    def callback() -> Inverse:
        world.value += amount
        world.trace.append(f"do:{name}")
        if ledger is not None:
            ledger.acquire(name)

        def undo() -> None:
            world.value -= amount
            world.trace.append(f"undo:{name}")
            if ledger is not None:
                ledger.release(name)

        return undo

    return callback


def adds_async(world: World, amount: int, name: str, /) -> Callback:
    """`adds`, as the `"coroutine"` shape with an awaitable inverse."""

    async def callback() -> Inverse:
        await asyncio.sleep(0)
        world.value += amount
        world.trace.append(f"do:{name}")

        async def undo() -> None:
            await asyncio.sleep(0)
            world.value -= amount
            world.trace.append(f"undo:{name}")

        return undo

    return callback


def adds_twice(world: World, amount: int, name: str, /) -> Callback:
    """The `"iterator"` shape: two steps, each with its own inverse (Definition 17's `ℑΓ`)."""

    def callback() -> Any:
        def steps() -> Any:
            for step in (1, 2):
                world.value += amount
                world.trace.append(f"do:{name}:{step}")

                def undo(step: int = step) -> None:
                    world.value -= amount
                    world.trace.append(f"undo:{name}:{step}")

                yield undo

        return steps()

    return callback


def eta() -> None:
    """Theorem 10's unit `ηΓ`: performs nothing, witnesses nothing (Algorithm 1 L6's `None`)."""
    return


async def compose_once(callback: Callback, /) -> Inverse | None:
    """Await a `compose_effects` result, asserting the one shape a composite ever has.

    §1.3 makes a composite Definition 19's degenerate one-step iterator — one coroutine —
    whatever the two halves were shaped like, so reading it with `read_callback` first is both
    the assertion and the way to await it without narrowing `Effect` by hand.
    """
    shape, obj = read_callback(callback())
    assert shape == "coroutine"
    result: Inverse | None = await obj
    return result


async def perform(callback: Callback, /) -> Chain:
    """Track one callback the way Algorithm 1 does, and hand back the `Chain` it folded.

    The `"value"`/`"coroutine"`/iterator shapes all go through `read_callback` + `advance`, so
    a test can drive any of this file's callbacks without caring which shape it is. No guard
    and no fiber: this is the tracking half alone, which is what the theorems are about.
    """
    sink = Accumulator()
    shape, obj = read_callback(callback())
    done = False
    while not done:
        match shape:
            case "aiterator" | "iterator":
                done, value = await advance(shape, obj)
            case "coroutine":
                done, value = True, await obj
            case _:
                done, value = True, obj
        sink.push(value)
    return sink.chain


# =====================================================================================
# Theorems 4, 7, 10, 11, 13, 14, 15, 16 (§4.1's matrix rows), at R-B.
# =====================================================================================


async def test_tracking_adds_no_detour() -> None:
    """Thm 4: `pr₁ ∘ trackΓ(f, g) = f ∘ pr₁` - the forward state is the effect's own, whatever
    candidate inverse is recorded alongside it, and recording one adds no detour.

    At R-B, tracking is `fold` (and `Accumulator.push`), so the theorem is: folding performs
    nothing, folds the inverse the callback actually returned, and leaves the same world
    whichever candidate inverse is handed to it - including a wrong one.
    """

    def wrong() -> None:
        """A candidate inverse that undoes nothing: Thm 4 holds for it too."""
        return

    worlds: list[World] = []
    for candidate_name in ("the real inverse", "a wrong inverse", "no inverse"):
        world = World(7)
        shape, obj = read_callback(adds(world, 3, "f")())
        assert shape == "value"
        real_inverse: Inverse = obj
        candidate: Inverse | None = {
            "the real inverse": real_inverse,
            "a wrong inverse": wrong,
            "no inverse": None,
        }[candidate_name]

        before_value, before_trace = world.value, list(world.trace)
        chain = fold(EMPTY, candidate)
        acc = Accumulator()
        acc.push(candidate)

        # folding is the whole of tracking, and it performs nothing: the world is untouched.
        assert (world.value, world.trace) == (before_value, before_trace)
        assert world.value == 10  # f's forward map alone, for every candidate
        # and it records the candidate itself, not a wrapper around it.
        assert chain == (() if candidate is None else (candidate,))
        assert acc.chain == chain
        worlds.append(world)

    assert [w.value for w in worlds] == [10, 10, 10]
    assert [w.trace for w in worlds] == [["do:f"]] * 3


async def test_accumulator_recovers_initial(ledger: Ledger) -> None:
    """Thm 7: `recoverΓ(trackΓ(f, g)(γ, φ)) = recoverΓ(γ, φ)` - the accumulator recovers the
    state it began at, and recovering after a tracked step gives what recovering before it
    would have.

    Driven on the real `Accumulator`/`lifo`: six effects of mixed shape are tracked onto one
    cell, and `run()` puts the world back and balances the ledger (Corollary 69's "what was
    installed is what was withdrawn").
    """
    world = World(100)
    acc = Accumulator()

    # recovering *before* any step: the accumulator is `idΓ` and recovery is a no-op.
    async with asyncio.timeout(5):
        await acc.run()
    assert world.value == 100

    for i in range(6):
        effect = adds_async(world, i + 1, f"e{i}") if i % 2 else adds(world, i + 1, f"e{i}", ledger=ledger)
        acc.extend(await perform(effect))
    assert world.value == 100 + sum(range(1, 7))
    assert not ledger.balanced()  # the three ledgered installs are standing

    async with asyncio.timeout(5):
        await acc.run()
    assert world.value == 100  # recoverΓ carried the effect context back to where it began
    assert ledger.balanced()
    assert [entry for entry in world.trace if entry.startswith("undo")] == [
        f"undo:e{i}" for i in reversed(range(6))
    ]


async def test_effect_composition_is_a_monoid() -> None:
    """Thm 10: `(𝔈Γ, ⋄)` is a monoid with unit `ηΓ`, over the real `compose_effects`.

    Associativity and both unit laws are read off the world: the forward trace, the forward
    value, the undo trace and the recovered value all agree between the two groupings. Part 2
    (the homomorphism from Definition 1's twisted composition monoid) is the last block: `⋄` of
    two one-shot effects agrees with the single effect whose forward map is `f₁ ∘ f₂` and whose
    inverse is `g₂ ∘ g₁`.
    """

    async def run(make: Callable[[World], Callback], /) -> tuple[int, list[str], int]:
        """Perform a composite, then revert it; report (value after, trace, value recovered)."""
        world = World(5)
        chain = await perform(make(world))
        after = world.value
        async with asyncio.timeout(5):
            await lifo(chain)
        return after, world.trace, world.value

    def f(world: World) -> Callback:
        return adds(world, 1, "f")

    def g(world: World) -> Callback:
        return adds_twice(world, 10, "g")

    def h(world: World) -> Callback:
        return adds_async(world, 100, "h")

    left = await run(lambda w: compose_effects(compose_effects(f(w), g(w)), h(w)))
    right = await run(lambda w: compose_effects(f(w), compose_effects(g(w), h(w))))
    assert left == right  # associativity, forward and backward
    assert left[1] == [
        "do:h",
        "do:g:1",
        "do:g:2",
        "do:f",
        "undo:f",
        "undo:g:2",
        "undo:g:1",
        "undo:h",
    ]
    assert left[0] == 5 + 100 + 20 + 1
    assert left[2] == 5

    def right_unit(make: Callable[[World], Callback], /) -> Callable[[World], Callback]:
        return lambda world: compose_effects(make(world), eta)

    def left_unit(make: Callable[[World], Callback], /) -> Callable[[World], Callback]:
        return lambda world: compose_effects(eta, make(world))

    for make in (f, g, h):
        bare = await run(make)
        assert await run(right_unit(make)) == bare
        assert await run(left_unit(make)) == bare

    # part 2: the homomorphism of Theorem 10(2). The image of a `(f, g)` pair is the callback
    # that performs `f` and returns `g`; `⋄` of two images is the image of Definition 1's
    # twisted composite `(f₁ ∘ f₂, g₂ ∘ g₁)`.
    def twisted(world: World) -> Callback:
        def callback() -> Inverse:
            world.value += 2  # f₂ first, then f₁
            world.trace.append("do:second")
            world.value *= 3
            world.trace.append("do:first")

            def undo() -> None:
                world.value //= 3  # g₁ first, then g₂
                world.trace.append("undo:first")
                world.value -= 2
                world.trace.append("undo:second")

            return undo

        return callback

    def scaled(world: World) -> Callback:
        def callback() -> Inverse:
            world.value *= 3
            world.trace.append("do:first")

            def undo() -> None:
                world.value //= 3
                world.trace.append("undo:first")

            return undo

        return callback

    composed = await run(lambda w: compose_effects(scaled(w), adds(w, 2, "second")))
    direct = await run(twisted)
    assert composed[0] == direct[0] == (5 + 2) * 3
    assert composed[2] == direct[2] == 5
    assert [entry.split(":")[0] for entry in composed[1]] == ["do", "do", "undo", "undo"]
    assert composed[1] == [
        "do:second",
        "do:first",
        "undo:first",
        "undo:second",
    ]


async def test_witnessing_survives_composition(ledger: Ledger) -> None:
    """Thm 11: `𝔈Γ∗` is closed under `⋄` (part 1) and a uniform inverse witnesses everywhere
    (part 2) - the composite inverse of `compose_effects`, applied to the state the composite
    forward produced, reverts it exactly.

    Checked two- and three-way, from several starting states, with a *per-state* inverse in the
    chain (a token pushed on a stack, revertible only at the state it was pushed at) so the
    hypothesis under test is Definition 8's witness and not a uniform `g ∘ f = id`.
    """
    for start in (-4, 0, 11):
        world = World(start)
        stack: list[str] = []

        def pushes(name: str, /, *, _world: World = world, _stack: list[str] = stack) -> Callback:
            def callback() -> Inverse:
                _stack.append(name)
                _world.value += len(name)
                ledger.acquire(name)

                def undo() -> None:
                    assert _stack[-1] == name, "an inverse met a state its application did not make"
                    _stack.pop()
                    _world.value -= len(name)
                    ledger.release(name)

                return undo

            return callback

        two = compose_effects(pushes("bb"), pushes("a"))
        chain = await perform(two)
        assert stack == ["a", "bb"]
        assert world.value == start + 3
        async with asyncio.timeout(5):
            await lifo(chain)
        assert (world.value, stack) == (start, [])  # the composite is witnessed at `start`

        three = compose_effects(compose_effects(pushes("dddd"), pushes("ccc")), pushes("a"))
        chain = await perform(three)
        assert stack == ["a", "ccc", "dddd"]
        async with asyncio.timeout(5):
            await lifo(chain)
        assert (world.value, stack) == (start, [])
        assert ledger.balanced()

        # the unit lies in `𝔈Γ∗` too: nothing performed, nothing to revert.
        assert await perform(compose_effects(eta, eta)) == EMPTY
        assert world.value == start


async def test_effect_preserves_diamond() -> None:
    """Thm 13: `effectΓ(f) ⋄ effectΓ(g) = effectΓ(f ⋄ g)`.

    At R-B, `effectΓ` is tracking onto the accumulator cell, so the equation says: tracking `g`
    and then `f` as two separate effects onto one `Accumulator` is indistinguishable from
    tracking their `⋄`-composite as one effect. Both sides are compared on the forward trace,
    the forward value, the undo trace and the recovered value - which is what makes a wrong
    inverse order inside `compose_effects` fail here rather than pass by luck.
    """
    for shapes in (
        (adds, adds_twice),
        (adds_twice, adds_async),
        (adds_async, adds),
        (adds_twice, adds_twice),
    ):
        make_f, make_g = shapes

        separate_world = World(2)
        separate = Accumulator()
        separate.extend(await perform(make_g(separate_world, 3, "g")))
        separate.extend(await perform(make_f(separate_world, 5, "f")))

        composite_world = World(2)
        lifted = Accumulator()
        lifted.extend(
            await perform(compose_effects(make_f(composite_world, 5, "f"), make_g(composite_world, 3, "g")))
        )

        assert separate_world.value == composite_world.value
        assert separate_world.trace == composite_world.trace

        async with asyncio.timeout(5):
            await separate.run()
            await lifted.run()
        assert separate_world.value == composite_world.value == 2
        assert separate_world.trace == composite_world.trace


async def test_lift_preserves_forward_map() -> None:
    """Thm 14: `pr₁ ∘ f' = f ∘ pr₁` (part 1) and `pr₁ ∘ g' = g ∘ pr₁` (part 2).

    At R-B (see the module docstring): tracking an effect leaves the same world as performing
    it untracked, and the inverse the tracking recorded does what the untracked application's
    own inverse does. Both halves are differences no correct `fold`/`push` can produce and the
    whole of what the collapse leaves of a statement about `pr₁`.
    """
    tracked_world, untracked_world = World(9), World(9)

    chain = await perform(adds_twice(tracked_world, 4, "e"))
    raw = adds_twice(untracked_world, 4, "e")()
    done = False
    inverses: list[Inverse] = []
    while not done:
        done, value = await advance("iterator", raw)
        if value is not None:
            inverses.append(value)

    # part 1: the forward map is the effect's own, tracked or not.
    assert tracked_world.value == untracked_world.value == 17
    assert tracked_world.trace == untracked_world.trace == ["do:e:1", "do:e:2"]
    assert len(chain) == len(inverses) == 2

    # part 2: applying the recorded inverses does what applying the ones the untracked
    # application returned does - the tracking recorded the inverse, it did not wrap it.
    async with asyncio.timeout(5):
        await lifo(chain)
        await lifo(tuple(reversed(inverses)))
    assert tracked_world.value == untracked_world.value == 9
    assert tracked_world.trace == untracked_world.trace


async def test_accumulator_restored_only_for_two_sided_inverse() -> None:
    """Thm 15, both halves of eq. 16's `g'(Δ) = (γ, φ ∘ g ∘ f)`.

    The state is recovered exactly whenever the inverse is witnessed where it was applied -
    both cases below. The *accumulator* is restored as well, i.e. `φ ∘ g ∘ f` behaves like `φ`,
    **iff** `g ∘ f = idΓ` everywhere. A monotone allocator is the counter-example: its inverse
    restores the one state it was captured at instead of undoing the step relatively, so it
    witnesses at `γ` and nowhere else.

    Read at R-B through `lifo`, which *is* function composition over a live world: the chain
    `(f, g, *φ)` applies `f`, then `g`, then `φ`, which is `φ ∘ g ∘ f`.
    """

    def forward(world: World, /) -> Inverse:
        """`f`: the step both cases take."""

        def step() -> None:
            world.value += 1

        return step

    def relative(world: World, /) -> Inverse:
        """A two-sided `g`: undoes the step from wherever it is applied."""

        def step() -> None:
            world.value -= 1

        return step

    def snapshot(world: World, captured: int, /) -> Inverse:
        """A monotone allocator's `g`: restores the one state it was captured at."""

        def step() -> None:
            world.value = captured

        return step

    def phi(world: World, /) -> Chain:
        """A state-dependent `φ`, so `φ(γ) ≠ φ(x)` for `γ ≠ x` and the iff can be read."""

        def double() -> None:
            world.value *= 2

        return fold(EMPTY, double)

    for two_sided in (True, False):
        # first half of eq. 16: at the state it was applied at, the state recovers exactly.
        applied = World(6)
        f, g = forward(applied), (relative(applied) if two_sided else snapshot(applied, 6))
        async with asyncio.timeout(5):
            await lifo((f, g))  # f first, then g: `g` meets the state `f` produced
        assert applied.value == 6

        # second half, the iff: is `φ ∘ g ∘ f` the same accumulator as `φ`? Read it at a state
        # the inverse was *not* captured at, which is where a one-state witness parts company
        # with a two-sided inverse.
        other, control = World(20), World(20)
        f_other = forward(other)
        g_other = relative(other) if two_sided else snapshot(other, 6)
        async with asyncio.timeout(5):
            await lifo((f_other, g_other, *phi(other)))
            await lifo(phi(control))
        restored = other.value == control.value
        assert restored is two_sided
        if not two_sided:
            assert (other.value, control.value) == (12, 40)  # φ(captured γ) vs φ(x)


async def test_reverse_order_revert_is_exact() -> None:
    """Thm 16: reverting a sequence of tracked effects in reverse order hands each inverse
    the state its own application produced. Each inverse here asserts on the live state it
    meets (its own token on top of a shared stack) before popping it, and the chain **mixes
    sync and awaitable inverses** against that one shared stack - a `gather`-based unwind
    would run several of these concurrently and fail the "my token is on top" assertion,
    rather than merely producing a wrong-but-undetected order."""
    stack: list[int] = []
    chain: Chain = EMPTY
    for i in range(8):
        stack.append(i)
        if i % 2 == 0:

            def sync_inverse(token: int = i) -> None:
                assert stack[-1] == token, f"inverse {token} did not meet its own state"
                stack.pop()

            chain = fold(chain, sync_inverse)
        else:

            async def async_inverse(token: int = i) -> None:
                await asyncio.sleep(0)
                assert stack[-1] == token, f"inverse {token} did not meet its own state"
                stack.pop()

            chain = fold(chain, async_inverse)

    async with asyncio.timeout(5):
        await lifo(chain)
    assert stack == []


# =====================================================================================
# `read_callback`, `advance`, `fold`, `lifo`, `composite`: the exported algebra directly.
# =====================================================================================


async def test_deep_accumulator_unwinds() -> None:
    """§1.3: 2000 mixed sync/awaitable inverses all apply, in order, with no `RecursionError`
    - the regression test for the tuple-not-closure-chain decision (a closure-chain `fold`
    raises `RecursionError` on CPython 3.15's default recursion limit well before 2000)."""
    n = 2000
    order: list[int] = []
    chain: Chain = EMPTY
    for i in range(n):
        if i % 2 == 0:

            def sync_inverse(token: int = i) -> None:
                order.append(token)

            chain = fold(chain, sync_inverse)
        else:

            async def async_inverse(token: int = i) -> None:
                await asyncio.sleep(0)
                order.append(token)

            chain = fold(chain, async_inverse)

    async with asyncio.timeout(60):
        await lifo(chain)
    assert order == list(reversed(range(n)))


async def test_cancelled_inverse_propagates_after_the_rest() -> None:
    """§2.9: a `CancelledError` raised by one inverse is never collected into the
    `RecoveryFailed` group; `lifo` runs the remaining inverses first and only then re-raises
    the cancellation, bare.

    (The §4.1 matrix's own line assigns this name to `..._engine.py` [U8]; the design's own
    U2 work-breakdown row (§5, U2) assigns the same name here instead, naming `lifo` as the
    function under test. `lifo` is this module's and `engine.execute` never routes a
    `CancelledError` through it - `execute` re-raises its own loop's cancellation directly - so
    the property is only checkable against `lifo`, which is what this test does. See the
    report's deviations.)
    """
    order: list[int] = []
    chain: Chain = EMPTY
    for i in range(5):
        if i == 2:

            async def cancels() -> None:
                await asyncio.sleep(0)
                raise asyncio.CancelledError

            chain = fold(chain, cancels)
        else:

            def records(token: int = i) -> None:
                order.append(token)

            chain = fold(chain, records)

    with pytest.raises(asyncio.CancelledError) as excinfo:
        async with asyncio.timeout(5):
            await lifo(chain)
    # newest-first order is 4, 3, 2(cancels), 1, 0 - the cancelled slot is skipped, everything
    # else, before AND after it, still ran.
    assert order == [4, 3, 1, 0]
    assert excinfo.value.__cause__ is None  # nothing else failed, so nothing is chained on


async def test_cancelled_inverse_still_reports_the_ordinary_failures() -> None:
    """§2.9, the compound case: a cancellation and an ordinary failure in one chain lose
    neither. The bare `CancelledError` propagates (so a cancelled teardown still cancels and
    `except asyncio.CancelledError` still matches) and the `RecoveryFailed` naming the breach
    §2.9 exists to report - inverses that ran at a state no application produced - is chained
    onto it as `__cause__` rather than dropped.

    The chain also carries *two* cancellations: the first is the one re-raised, since a second
    is the same cancellation arriving again rather than a second event.
    """
    order: list[int] = []
    first = asyncio.CancelledError("the first")
    second = asyncio.CancelledError("the second")
    broken = ValueError("a bad inverse")

    def cancels_late() -> None:
        order.append(4)
        raise first

    def fails() -> None:
        order.append(3)
        raise broken

    def cancels_early() -> None:
        order.append(2)
        raise second

    def records(token: int, /) -> Inverse:
        def inverse() -> None:
            order.append(token)

        return inverse

    # newest-first application order: cancels_late, fails, cancels_early, 1, 0
    chain: Chain = (cancels_late, fails, cancels_early, records(1), records(0))
    with pytest.raises(asyncio.CancelledError) as excinfo:
        async with asyncio.timeout(5):
            await lifo(chain)

    assert excinfo.value is first  # the first cancellation, not the last
    assert order == [4, 3, 2, 1, 0]  # every inverse behind both raises still ran
    cause = excinfo.value.__cause__
    assert isinstance(cause, RecoveryFailed)
    assert cause.exceptions == (broken,)  # the cancellations are never group members
    assert "inverses raised while reverting" in str(cause)


async def test_lifo_groups_ordinary_failures_without_losing_the_rest() -> None:
    """§2.9: an ordinary raising inverse does not strand the ones behind it, and is reported
    as a `RecoveryFailed` naming it, not silently swallowed."""
    order: list[int] = []
    chain: Chain = EMPTY
    for i in range(4):
        if i == 1:

            def bad() -> None:
                raise ValueError("bad inverse")

            chain = fold(chain, bad)
        else:

            def ok(token: int = i) -> None:
                order.append(token)

            chain = fold(chain, ok)

    with pytest.raises(RecoveryFailed) as excinfo:
        async with asyncio.timeout(5):
            await lifo(chain)
    assert len(excinfo.value.exceptions) == 1
    assert isinstance(excinfo.value.exceptions[0], ValueError)
    assert order == [3, 2, 0]  # newest-first, skipping only the raising one


async def test_lifo_reports_every_failure_in_one_group() -> None:
    """§2.9: *every* raise is reported, each in the group, and a `BaseException` is admitted -
    which is why `RecoveryFailed` derives from `BaseExceptionGroup` (§1.1)."""

    def bad_value() -> None:
        raise ValueError("first")

    async def bad_runtime() -> None:
        await asyncio.sleep(0)
        raise RuntimeError("second")

    def bad_base() -> None:
        raise KeyboardInterrupt("third")

    with pytest.raises(RecoveryFailed) as excinfo:
        async with asyncio.timeout(5):
            await lifo((bad_value, bad_runtime, bad_base))
    assert [type(exc) for exc in excinfo.value.exceptions] == [
        ValueError,
        RuntimeError,
        KeyboardInterrupt,
    ]
    assert excinfo.value.subgroup(ValueError) is not None  # `derive` keeps the type (§1.1)


async def test_compensation_carries_no_independence() -> None:
    """§6.1, negative: composing inverses LIFO carries **no** independence claim - the two
    application orders of a non-commuting pair give different results, so Theorem 43's
    independence hypothesis (Definition 46) is not implied by `fold`/`lifo` composing them."""

    async def unwind(first: str, second: str, /) -> int:
        """Track two compensations in order and apply the chain `fold` built."""
        state = {"x": 10}

        def compensation(op: str, /) -> Inverse:
            def inverse() -> None:
                if op == "double":
                    state["x"] *= 2
                else:
                    state["x"] += 1

            return inverse

        chain = fold(fold(EMPTY, compensation(first)), compensation(second))
        assert len(chain) == 2
        async with asyncio.timeout(5):
            await lifo(chain)
        return state["x"]

    # `fold` prepends, so the *second*-tracked compensation runs first (R-A, LIFO).
    assert await unwind("double", "add_one") == 22  # +1 then double
    assert await unwind("add_one", "double") == 21  # double then +1


async def test_read_callback_is_four_way() -> None:
    """§1.3: all four `Shape`s drive - a plain inverse and `None` as `"value"`, a coroutine
    object as `"coroutine"`, a sync generator as `"iterator"` (stepped with `next`, never
    `anext`, which would raise `TypeError`), and an async generator as `"aiterator"`."""

    def plain_inverse() -> None:
        return None

    shape, obj = read_callback(plain_inverse)
    assert shape == "value"
    assert obj is plain_inverse

    shape, obj = read_callback(None)
    assert shape == "value"
    assert obj is None

    async def coro_fn() -> Inverse | None:
        result: Inverse | None = plain_inverse
        return result

    coro = coro_fn()
    try:
        shape, obj = read_callback(coro)
        assert shape == "coroutine"
        assert obj is coro
        assert await coro is plain_inverse
    finally:
        coro.close()

    def gen() -> Any:
        yield plain_inverse

    sync_iterator = gen()
    try:
        shape, obj = read_callback(sync_iterator)
        assert shape == "iterator"
        assert obj is sync_iterator
        assert not hasattr(sync_iterator, "__anext__")
        # the sync shape is stepped with `next`: `anext` on it raises `TypeError`, which is the
        # whole reason `Shape` has four members and not three.
        with pytest.raises(TypeError):
            await anext(sync_iterator)
    finally:
        sync_iterator.close()

    async def agen() -> Any:
        yield plain_inverse

    async_iterator = agen()
    try:
        shape, obj = read_callback(async_iterator)
        assert shape == "aiterator"
        assert obj is async_iterator
    finally:
        await async_iterator.aclose()


async def test_read_callback_reads_any_awaitable_as_a_coroutine() -> None:
    """§1.3: `"coroutine"` is the *awaitable* branch, not the `async def` branch - a future and
    an object with `__await__` of its own are both one step away from their inverse, which is
    what `Effect`'s `Awaitable[Inverse | None]` arm admits."""

    def plain_inverse() -> None:
        return None

    future: asyncio.Future[Inverse | None] = asyncio.get_running_loop().create_future()
    future.set_result(plain_inverse)
    shape, obj = read_callback(future)
    assert shape == "coroutine"
    assert await obj is plain_inverse

    class Custom:
        """An awaitable that is not a coroutine and not a future."""

        def __await__(self) -> Any:
            return iter(())

    shape, _ = read_callback(Custom())
    assert shape == "coroutine"


async def test_advance_reports_done_with_no_value_on_exhaustion() -> None:
    """Alg 1 L6-7: the terminating call of either iterator shape reports `(True, None)`, never
    `(True, <last value>)` - Python has no way to attach a return value to the call that raises
    `StopIteration`/`StopAsyncIteration`, which is exactly why `fold`'s `new is None` no-op
    branch exists (Alg 1 L6's `if value then`)."""

    def gen() -> Any:
        yield (lambda: None)

    sync_iterator = gen()
    done, value = await advance("iterator", sync_iterator)
    assert done is False
    assert value is not None
    done, value = await advance("iterator", sync_iterator)
    assert done is True
    assert value is None

    async def agen() -> Any:
        yield (lambda: None)

    async_iterator = agen()
    done, value = await advance("aiterator", async_iterator)
    assert done is False
    done, value = await advance("aiterator", async_iterator)
    assert (done, value) == (True, None)


async def test_advance_refuses_a_one_step_shape() -> None:
    """`advance` is the helper over the two *iterator* shapes; `"coroutine"` and `"value"` are
    Definition 19's one-step iterators the caller's own loop finishes, and handing one to
    `advance` is a bug in the caller, reported as one."""
    with pytest.raises(AssertionError) as excinfo:
        await advance("value", lambda: None)
    assert "read_callback" in str(excinfo.value)


async def test_fold_is_a_pure_lifo_prepend() -> None:
    """Definition 18's `φ ∘ g` realized as a tuple prepend (R-A): the newest inverse is at
    position 0, `fold` never calls anything, and `fold(acc, None)` is a no-op (Alg 1 L6)."""
    calls: list[str] = []

    def a() -> None:
        calls.append("a")

    def b() -> None:
        calls.append("b")

    chain = fold(fold(EMPTY, a), b)
    assert chain == (b, a)
    assert calls == []  # folding never performs anything

    assert fold(chain, None) is chain  # Alg 1 L6's `if value then`
    assert fold(EMPTY, None) == EMPTY


async def test_composite_is_lifo_over_the_chain() -> None:
    """`composite(chain)` is `partial(lifo, chain)`: a zero-arg callable whose call returns the
    awaitable `lifo(chain)` would, applying the chain newest-first. Built with `fold` so the
    order asserted here is the order tracking produces, not a hand-written tuple."""
    order: list[str] = []
    chain: Chain = EMPTY

    def records(name: str, /) -> Inverse:
        def inverse() -> None:
            order.append(name)

        return inverse

    for name in ("first tracked", "second tracked"):
        chain = fold(chain, records(name))

    runner = composite(chain)
    async with asyncio.timeout(5):
        await runner()
    assert order == ["second tracked", "first tracked"]

    order.clear()
    async with asyncio.timeout(5):
        await runner()  # the handle is reusable: each call is a fresh application
    assert order == ["second tracked", "first tracked"]


async def test_identity_and_empty_are_the_degenerate_accumulator() -> None:
    """`EMPTY` is `idΓ` as a value (Alg 1 L3 and L27) and `IDENTITY` is `idΓ` as the awaitable
    `Composite` the degenerate cases need: both recover a world by doing nothing to it."""
    assert EMPTY == ()
    world = World(3)
    async with asyncio.timeout(5):
        await IDENTITY()  # the degenerate `Composite`: awaitable, and it does nothing
        await lifo(EMPTY)
        await composite(EMPTY)()
    assert (world.value, world.trace) == (3, [])


# =====================================================================================
# `compose_effects`: Definition 9 on the real callbacks, including its failure path.
# =====================================================================================


async def test_compose_effects_sequences_forward_and_inverse_order() -> None:
    """Definition 9 on the exported function: `g` performs before `f` (forward order) and the
    composite inverse reverts `f` before `g` (`s ∘ t`, R-A), with a generator-shaped half so
    the four-way `Effect` polymorphism is exercised through `compose_effects` too."""
    world = World()
    composed = compose_effects(adds_twice(world, 1, "f"), adds(world, 10, "g"))

    shape, obj = read_callback(composed())
    assert shape == "coroutine"  # a composite is always one awaitable step (§1.3)
    assert world.trace == []  # and it performs nothing until awaited
    inverse = await obj
    assert world.trace == ["do:g", "do:f:1", "do:f:2"]  # g first, then f in full
    assert world.value == 12

    assert inverse is not None
    result = inverse()
    if result is not None:
        await result
    # f's inverses (the later effect) revert first, in f's own newest-first order, then g's
    assert world.trace[3:] == ["undo:f:2", "undo:f:1", "undo:g"]
    assert world.value == 0


async def test_compose_effects_collapses_the_degenerate_cases() -> None:
    """A composite with nothing to revert returns `None` (Alg 1 L6's own no-op input), and one
    with a single inverse returns that inverse itself rather than a one-element wrapper."""
    assert await compose_once(compose_effects(eta, eta)) is None

    world = World()
    only = await compose_once(compose_effects(eta, adds(world, 1, "g")))
    assert only is not None
    assert only() is None  # the one inverse itself, not a `composite` wrapper around it
    assert world.trace == ["do:g", "undo:g"]
    assert world.value == 0


async def test_compose_effects_unwinds_what_it_installed_when_a_half_raises() -> None:
    """A raise inside the composite reverts what the composite already installed, then
    propagates.

    Definition 9 has no failure case and the composite's only channel for its inverses is its
    return value, which a propagating exception destroys - so without the unwind the earlier
    half's effects would stand with nothing left able to revert them (OD-6's "nothing installed
    is unrecoverable", broken by the one function that exists to compose). Three failure
    points: `f` raising after `g` finished, a later step of `g`'s own iterator raising, and the
    very first call raising with nothing yet installed.
    """
    world = World(50)

    def raises(message: str, /) -> Callback:
        def callback() -> Inverse:
            world.trace.append(f"do:{message}")
            raise RuntimeError(message)

        return callback

    with pytest.raises(RuntimeError, match="f blew up"):
        async with asyncio.timeout(5):
            await compose_once(compose_effects(raises("f blew up"), adds(world, 7, "g")))
    assert world.trace == ["do:g", "do:f blew up", "undo:g"]
    assert world.value == 50  # g's effect was reverted, not left standing

    world.trace.clear()

    def half_bad(name: str, /) -> Callback:
        """An iterator effect whose *second* step raises, the first already installed."""

        def callback() -> Any:
            def steps() -> Any:
                world.value += 1
                world.trace.append(f"do:{name}:1")

                def undo() -> None:
                    world.value -= 1
                    world.trace.append(f"undo:{name}:1")

                yield undo
                raise RuntimeError("second step blew up")

            return steps()

        return callback

    with pytest.raises(RuntimeError, match="second step blew up"):
        async with asyncio.timeout(5):
            await compose_once(compose_effects(adds(world, 100, "f"), half_bad("g")))
    assert world.trace == ["do:g:1", "undo:g:1"]  # f never ran; g's own step was reverted
    assert world.value == 50

    world.trace.clear()
    with pytest.raises(RuntimeError, match="g blew up"):
        async with asyncio.timeout(5):
            await compose_once(compose_effects(adds(world, 1, "f"), raises("g blew up")))
    assert world.trace == ["do:g blew up"]  # nothing installed, nothing to unwind
    assert world.value == 50


async def test_compose_effects_chains_an_unwind_failure_onto_the_original_raise() -> None:
    """When the unwind itself fails, the raise the caller sees is still the one that stopped
    the composite, with the recovery failure chained onto it as `__cause__` - the same rule
    `lifo` follows for a cancellation (§2.9): report the breach, never swap the exception."""
    world = World()

    def bad_inverse() -> Callback:
        def callback() -> Inverse:
            world.trace.append("do:g")

            def undo() -> None:
                raise ValueError("this inverse is broken")

            return undo

        return callback

    def raises() -> Callback:
        def callback() -> Inverse:
            raise RuntimeError("f blew up")

        return callback

    with pytest.raises(RuntimeError, match="f blew up") as excinfo:
        async with asyncio.timeout(5):
            await compose_once(compose_effects(raises(), bad_inverse()))
    cause = excinfo.value.__cause__
    assert isinstance(cause, RecoveryFailed)
    assert [type(exc) for exc in cause.exceptions] == [ValueError]


async def test_compose_effects_unwinds_on_cancellation() -> None:
    """A cancellation mid-composite is no different: what the composite installed is reverted
    and the `CancelledError` propagates, so a composite cancelled between its two halves leaves
    nothing standing that nothing can revert."""
    world = World(1)
    started = asyncio.Event()

    def blocks() -> Callback:
        async def callback() -> Inverse:
            started.set()
            await asyncio.Event().wait()  # never completes: cancelled from outside
            return lambda: None

        return callback

    composed = compose_effects(blocks(), adds(world, 4, "g"))

    async def drive() -> None:
        await compose_once(composed)

    task = asyncio.create_task(drive())
    async with asyncio.timeout(5):
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert world.trace == ["do:g", "undo:g"]
    assert world.value == 1


# =====================================================================================
# The `Accumulator` cell: push/extend/run/reset and the per-episode `epoch` guard (OD-7).
# =====================================================================================


async def test_accumulator_push_prepends_and_run_applies_lifo() -> None:
    order: list[str] = []
    acc = Accumulator()
    acc.push(lambda: order.append("a"))
    acc.push(lambda: order.append("b"))
    assert len(acc.chain) == 2
    async with asyncio.timeout(5):
        await acc.run()
    assert order == ["b", "a"]


def test_accumulator_push_ignores_none() -> None:
    acc = Accumulator()
    acc.push(None)
    assert acc.chain == EMPTY


def test_accumulator_extend_prepends_the_whole_chain_as_newer() -> None:
    acc = Accumulator()
    acc.push(lambda: None)  # one existing entry
    existing = acc.chain
    incoming: Chain = (lambda: None, lambda: None)
    acc.extend(incoming)
    assert acc.chain == incoming + existing
    acc.extend(EMPTY)
    assert acc.chain == incoming + existing


def test_accumulator_reset_clears_the_chain_and_bumps_the_epoch() -> None:
    acc = Accumulator()
    acc.push(lambda: None)
    assert acc.epoch == 0
    acc.reset()
    assert acc.chain == EMPTY
    assert acc.epoch == 1
    acc.reset()
    assert acc.epoch == 2


def test_accumulator_is_compared_by_identity() -> None:
    """§1.3: the cell compares by identity and stays hashable - "`fiber.dispose` is the same
    slot `ctx.effect` writes and Line 26 applies" (§1.10a) is a claim about identity, which a
    generated `__eq__` over `(chain, epoch)` would make false for two different cells."""
    one, two = Accumulator(), Accumulator()
    assert one == one
    assert one != two
    assert len({one, two}) == 2


def test_accumulator_push_with_a_stale_epoch_raises_dead_context() -> None:
    """OD-7: a push whose `epoch` no longer matches the cell's current one is refused -
    the mechanism `test_stale_episode_cannot_install` (U11, `context.py`) exercises end to
    end; this is the direct unit test of the cell itself."""
    acc = Accumulator()
    acc.push(lambda: None, epoch=0)  # the current epoch: accepted
    assert len(acc.chain) == 1

    acc.reset()  # epoch is now 1
    with pytest.raises(DeadContext) as excinfo:
        acc.push(lambda: None, epoch=0)  # stale: refused
    assert acc.chain == EMPTY  # the refused push installed nothing
    assert "epoch 0" in str(excinfo.value)
    assert "epoch 1" in str(excinfo.value)

    acc.push(lambda: None, epoch=1)  # the new, current epoch: accepted
    assert len(acc.chain) == 1
    acc.push(lambda: None)  # and a push carrying no epoch is never refused
    assert len(acc.chain) == 2


def test_accumulator_run_is_the_awaited_composite_shape() -> None:
    """`run` is the awaitable Algorithm 5 Line 26 applies (`await fiber.dispose()`), and it
    builds that awaitable per call rather than performing anything when it is referenced."""
    order: list[str] = []
    acc = Accumulator()
    acc.push(lambda: order.append("only"))
    coro: Coroutine[Any, Any, None] = acc.run()
    assert asyncio.iscoroutine(coro)
    assert order == []  # nothing ran until it is awaited
    coro.close()
    assert callable(composite(acc.chain))


# =====================================================================================
# §11: the accumulator shrinks. `without` is the pure half, `discard` the cell's.
# =====================================================================================


class Twin:
    """An `Inverse` that compares equal to every other `Twin` — the shape `is` protects.

    A component-supplied inverse may be any callable, a dataclass instance or a bound method
    among them, so `==` over the chain is not identity in general; dropping the wrong entry
    loses an effect's undo, which is the one thing OD-6 forbids.
    """

    def __init__(self, ran: list[str], label: str, /) -> None:
        self.ran = ran
        self.label = label

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Twin)

    def __hash__(self) -> int:
        return 0

    def __call__(self) -> None:
        self.ran.append(self.label)


def test_without_drops_the_entry_by_identity_and_leaves_an_equal_one() -> None:
    """`without` is `φ` minus one entry, by `is` and never by `==`, and it is total.

    The two `Twin`s compare equal, so a `!=` filter would drop both and the chain would lose
    an inverse that was never discarded. A chain the entry is not in comes back unchanged —
    the same object, so a second discard costs nothing — and `without` performs nothing.
    """
    ran: list[str] = []
    first, second = Twin(ran, "first"), Twin(ran, "second")
    assert first == second and first is not second
    chain: Chain = fold(fold(EMPTY, first), second)
    assert chain == (second, first)

    assert without(chain, second) == (first,)
    assert without(chain, second)[0] is first
    assert without(chain, first) == (second,)
    assert without(chain, first)[0] is second
    assert ran == []  # dropping an entry performs nothing

    absent = Twin(ran, "absent")
    assert without(chain, absent) is chain  # total, and the same value
    assert without(EMPTY, absent) == EMPTY


def test_discard_drops_the_cells_entry_and_is_idempotent() -> None:
    """`Accumulator.discard` is `without` applied to the cell, and it may be called twice.

    §11's two callers both reach it on a path that can run more than once — `Runtime.remove`
    after the handle has already dropped itself, `engine.arm` on a handle whose caller's
    episode has moved on — so a second discard must find nothing rather than refuse.
    """
    order: list[str] = []
    acc = Accumulator()
    kept = lambda: order.append("kept")  # noqa: E731 - an inverse, named for the assertion
    dropped = lambda: order.append("dropped")  # noqa: E731
    acc.push(kept)
    acc.push(dropped)
    assert acc.chain == (dropped, kept)

    acc.discard(dropped)
    assert len(acc.chain) == 1 and acc.chain[0] is kept
    acc.discard(dropped)  # idempotent
    assert len(acc.chain) == 1 and acc.chain[0] is kept
    assert order == []  # a discard never applies what it drops


def test_a_discard_from_a_closed_episode_cannot_touch_the_live_chain() -> None:
    """The epoch: `discard` carries none and needs none (§11, `Accumulator.discard`).

    `reset` empties the chain as it bumps the epoch, and every entry §11 discards is a closure
    built fresh per `arm`, so an entry of a closed episode is **absent** from the next
    episode's chain: the discard is inert by identity rather than by a comparison. It must not
    refuse either — a `Runtime.remove` whose parent has since reloaded would raise where it
    has simply nothing to drop.
    """
    acc = Accumulator()
    stale = lambda: None  # noqa: E731 - episode 0's entry
    acc.push(stale)
    acc.reset()  # the episode closes: chain EMPTY, epoch 1

    live = lambda: None  # noqa: E731 - episode 1's entry
    acc.push(live)
    acc.discard(stale)  # a leftover task of the closed episode, dropping its own entry
    assert acc.chain == (live,)
    assert acc.epoch == 1


async def test_a_discard_during_an_unwind_does_not_perturb_it() -> None:
    """An unwind in flight is unperturbed: `run`/`lifo` read the chain **once**.

    Theorem 16's exactness is over the chain as the unwind read it, so an entry dropped while
    a slower inverse ahead of it is still awaiting must still run. `discard` rebinds the field
    to a new tuple and `lifo` iterates the tuple it was handed, which is what makes that true;
    rewriting `lifo` to re-read `self.chain` per step fails this test.
    """
    order: list[str] = []
    gate = asyncio.Event()
    acc = Accumulator()

    def quick() -> None:
        order.append("quick")

    async def slow() -> None:
        order.append("slow:begin")
        await gate.wait()
        order.append("slow:end")

    acc.push(quick)
    acc.push(slow)  # newest first, so `slow` runs ahead of `quick`
    unwinding = asyncio.ensure_future(acc.run())
    await asyncio.sleep(0)
    assert order == ["slow:begin"]  # the chain has been read and the first inverse is awaiting

    acc.discard(quick)  # the entry the unwind has not reached yet
    assert acc.chain == (slow,)

    gate.set()
    async with asyncio.timeout(5):
        await unwinding
    assert order == ["slow:begin", "slow:end", "quick"]
