"""Algorithm 1's shell: the guard before the first step, LIFO folding, at-most-once shared
disposal, the in-flight await, lazy scheduling, cancellation (OD-6), a raising inverse
(§2.9), a coroutine- or value-shaped callback as Definition 19's degenerate one-step
iterator, and reentrant disposal detected by task identity.

Every test here drives the real `cordis.engine.execute` / `cordis.engine.arm` over a real
`cordis.effects.Accumulator`, with `conftest`'s `FakeHost.spawn` as the `Spawn` the design
forbids `engine` from reaching for itself. Nothing about an inverse is faked: the "world" a
test reverts is a plain list whose contents are the assertion.

`execute`'s sink is the caller's cell, so each test's claim about "what is installed" is read
off `Accumulator.chain` and each claim about "what is withdrawn" by awaiting `Accumulator.run`
or the `dispose` handle - which is the same path `Algorithm 5 Line 26` takes.

Two readings this file fixes, because §4.1's one-line rows are shorter than the semantics:

- **A guard already false at entry applies nothing, for all four shapes** - §4.1's eq.-19 row
  read literally. This unit originally shipped the weaker reading, on §2.1's "Unconditional
  start (Line 2)" bullet: Line 2 ran whatever the guard said, and for the `"value"` shape Line
  2 **is** the whole effect, so a disarmed plain-function callback was applied and the loop
  head then dropped the inverse it was holding - installed, unrevertible by any chain, which is
  the one outcome OD-6 forbids. The wave-4 integration reads the guard once ahead of Line 2
  (§2.1, corrected there too), so `test_plain_callback_is_one_shot_iterator` now asserts that
  the body never runs, and `test_coroutine_callback_consults_the_guard` that the coroutine is
  not even built. Both blocks asserted the defect before that, which is why their docstrings
  say so.
- **`recover` must reach the unwind however the effect task ended.** Algorithm 1 Lines 15-16
  are `recover <- await task` then `recover()`, and `execute` re-raises a `CancelledError`
  (OD-6), so a cancelled effect task makes Line 15 raise. `test_dispose_unwinds_after_a_
  cancelled_effect_task` is the one test here with no §4.1 row: it pins the hole, because
  skipping the unwind there would strand every inverse the completed iterations produced,
  which is exactly what OD-6's "nothing installed is unrecoverable" forbids.

Five further tests carry no §4.1 row of their own because they pin semantics §1.3, §1.9 and
§2.1 state in prose and the matrix never turns into a row. All five were added by the
adversarial review of this unit, three of them against a defect it found:

- `test_stale_epoch_push_refuses_and_propagates`: §1.9's `epoch` keyword and OD-7. It is
  `reload` that uses it (`epoch=fiber.dispose.epoch`, §2.5), and `execute`'s whole contract
  for it - the refusal **propagates** rather than being returned as the iteration's raise,
  because the `DeadContext` is about the caller's episode - was untested.
- `test_sync_generator_is_driven_without_anext`: §2.1's "Four shapes, not three". The
  `"iterator"` arm of the one loop had no test at all; `await anext(obj)` in its place raises
  `TypeError` on every sync generator a component writes.
- `test_callback_raise_reaches_on_raise_at_once` and
  `test_plain_callback_raise_reaches_on_raise`: §2.1's "A raise reaches the fiber when it
  happens, not at teardown", in both the iterating and the degenerate shape. The second is the
  regression test for the `"value"`-shape defect: Line 2 sat outside `execute`'s `try`, so
  §1.10a's own worked example - `ctx.effect(start_server)` with a plain `start_server` that
  cannot bind its port - propagated past the engine, never reached `on_raise`, and surfaced out
  of `dispose()` at teardown as if it were a recovery failure.
- `test_reentrant_dispose_from_an_inverse_raises`: Alg 1 L13 one task over. The identity test
  covered the callback's task but not the unwind's, so an inverse that disposed its own effect
  deadlocked - in the one task `Runtime.shutdown` is forbidden to cancel (§1.10c), so the hang
  outlasted the grace period.
"""

import asyncio
from collections.abc import AsyncIterator, Coroutine, Iterator
from typing import Any

import pytest
from libs.cordis.tests.conftest import FakeHost, Ledger

from cordis.effects import Accumulator, Dispose, Inverse
from cordis.engine import arm, execute
from cordis.errors import DeadContext, EffectAbandoned, RecoveryFailed, ReentrantDispose

TIMEOUT = 5.0
"""Every await in this file is bounded, so a wrong implementation fails rather than hangs."""


def _always() -> bool:
    """The `armed`-shaped guard of a healthy effect: Algorithm 1 Line 11's `() -> armed`."""
    return True


def _never() -> bool:
    """A guard already false at entry (Algorithm 1 Line 4, read before the first step)."""
    return False


# =====================================================================================
# Algorithm 1 Lines 1-8: `execute`
# =====================================================================================


async def test_guard_false_at_entry_applies_nothing() -> None:
    """Alg 1 L4: a guard false at entry takes zero steps and `__anext__` is never called.

    The effect is *never applied*, not "applied and then reverted", which is the whole content
    of consulting the guard before the first step rather than after it.
    """
    steps: list[str] = []

    async def effect() -> AsyncIterator[Inverse | None]:
        steps.append("stepped")
        yield lambda: steps.append("reverted")

    sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        raised = await execute(effect, _never, sink)

    assert raised is None
    assert steps == []
    assert sink.chain == ()


async def test_plain_callback_is_one_shot_iterator() -> None:
    """Eq. 19: a plain function is the degenerate one-step iterator, driven by the one loop.

    With the guard open it takes exactly one step and folds the inverse it already had in
    hand. With the guard shut **the body never runs**: for this shape Line 2 *is* the effect,
    so the guard is read once ahead of it (§2.1's "never applied, not applied then reverted",
    now true of all four shapes). This block asserted the opposite until the wave-4
    integration - the body ran and the inverse it returned was dropped by the loop head,
    leaving an applied effect no chain could revert, which is OD-6's one prohibition.
    """
    applied: list[str] = []

    def effect() -> Inverse:
        applied.append("applied")
        return lambda: applied.append("reverted")

    open_sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _always, open_sink) is None
    assert applied == ["applied"]
    assert len(open_sink.chain) == 1

    async with asyncio.timeout(TIMEOUT):
        await open_sink.run()
    assert applied == ["applied", "reverted"]

    shut_sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _never, shut_sink) is None
    assert shut_sink.chain == ()
    assert applied == ["applied", "reverted"]  # the second call never happened


async def test_coroutine_callback_consults_the_guard() -> None:
    """Eq. 19 + Alg 1 L4: a plain `async def` callback is one-step and guarded like any other.

    Calling the callback builds the coroutine and runs none of its body, so a guard already
    false here applies nothing - and since the wave-4 integration it does not even *build*
    the coroutine, because the guard is read ahead of Line 2. That is the stronger claim: a
    coroutine the loop will never await is an un-applied effect plus a RuntimeWarning.
    """
    applied: list[str] = []
    built: list[Coroutine[Any, Any, Inverse | None]] = []

    async def body() -> Inverse | None:
        applied.append("applied")
        return lambda: applied.append("reverted")

    def effect() -> Coroutine[Any, Any, Inverse | None]:
        coro = body()
        built.append(coro)
        return coro

    shut_sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _never, shut_sink) is None
    assert applied == []
    assert shut_sink.chain == ()
    assert built == []  # not even constructed: the guard is read ahead of Line 2

    open_sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _always, open_sink) is None
    assert applied == ["applied"]
    assert len(open_sink.chain) == 1


async def test_sync_generator_is_driven_without_anext() -> None:
    """§2.1 "Four shapes, not three": a plain generator callback has no `__anext__`.

    `Effect` admits a sync `Iterator` as well as an `AsyncIterator`, so the `"iterator"` arm of
    the one loop is driven here with everything the async-generator shape gets - a step per
    pass, the fold before termination is tested, LIFO on the way out, and the guard consulted
    before the first step. An engine that reached for `await anext(obj)` instead of
    `effects.advance` raises `TypeError` on every sync generator a component writes, and no
    other test in this file would see it.
    """
    order: list[str] = []

    def effect() -> Iterator[Inverse | None]:
        order.append("first step")
        yield lambda: order.append("undo first")
        order.append("second step")
        yield lambda: order.append("undo second")

    sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _always, sink) is None
    assert order == ["first step", "second step"]
    assert len(sink.chain) == 2

    async with asyncio.timeout(TIMEOUT):
        await sink.run()
    assert order == ["first step", "second step", "undo second", "undo first"]

    # And Line 4 governs it like any other shape. Calling a *generator function* only builds
    # the generator, so unlike the plain-function shape nothing of its body has run.
    order.clear()
    shut_sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _never, shut_sink) is None
    assert order == []
    assert shut_sink.chain == ()


async def test_plain_callback_raise_is_returned_not_propagated() -> None:
    """§4.4 at Line 2: for the `"value"` shape **Line 2 is the step**, so its raise is returned.

    §1.10a's worked example is this shape - `ctx.effect(start_server)` where `start_server`
    binds a port and returns the closer - and a bind that fails is a component failing to
    install, which is §4.4's Failure and `execute`'s return value. If it propagated instead,
    `arm`'s wrapper would never reach `on_raise` (the next two tests), `reload`'s Line 15 would
    bypass `decide_reload_exit` entirely, and nothing would ever reach `fiber.outcome` with
    origin `"iteration"`.

    A `CancelledError` at Line 2 is still the host's and still re-raised (OD-6): the failure
    route added here must not swallow one.
    """
    boom = ConnectionRefusedError("port 8080 is already bound")

    def start_server() -> Inverse:
        raise boom

    sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        raised = await execute(start_server, _always, sink)

    assert raised is boom
    assert sink.chain == ()  # it installed nothing, so there is nothing to withdraw

    def cancelled_before_the_first_step() -> Inverse:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(TIMEOUT):
            await execute(cancelled_before_the_first_step, _always, Accumulator())

    # That one was raised synchronously by the callback rather than delivered by `cancel()`, so
    # this task must carry no pending cancellation into the next await - the one place in this
    # file where catching a `CancelledError` could otherwise leak into the following test.
    running = asyncio.current_task()
    assert running is not None and running.cancelling() == 0
    async with asyncio.timeout(TIMEOUT):
        assert await execute(start_server, _always, Accumulator()) is boom


async def test_stale_epoch_push_refuses_and_propagates() -> None:
    """§1.9's `epoch` + OD-7: a step of a closed episode may not install on the next one's cell.

    `reload` calls `execute(fiber.apply, ..., fiber.dispose, epoch=fiber.dispose.epoch)` (§2.5),
    so the epoch is captured as the episode begins, and `unload`'s `reset` bumps it (Algorithm 5
    Line 27). A later step of the abandoned episode must be refused: the new episode would
    otherwise withdraw something it never installed, which is Corollary 69's exactness in the
    other direction.

    The `DeadContext` is about the **caller's** episode rather than a failure of this effect, so
    it **propagates** rather than being returned as this iteration's raise - which is why
    `sink.push` sits outside the loop's `try`. The step's body did run, and the test says so
    rather than implying the refusal un-ran it: what the epoch buys is that the inverse is never
    folded onto a cell that would apply it on behalf of a different episode.
    """
    installed: list[str] = []
    sink = Accumulator()
    resumed = asyncio.Event()
    release = asyncio.Event()

    async def effect() -> AsyncIterator[Inverse | None]:
        installed.append("first")
        yield lambda: installed.append("undo first")
        resumed.set()
        await release.wait()
        installed.append("second")
        yield lambda: installed.append("undo second")

    driver = asyncio.ensure_future(execute(effect, _always, sink, epoch=sink.epoch))
    async with asyncio.timeout(TIMEOUT):
        await resumed.wait()
    assert len(sink.chain) == 1

    sink.reset()  # Alg 5 Line 27: the episode ends, the chain is cleared, the epoch moves on
    release.set()

    with pytest.raises(DeadContext):
        async with asyncio.timeout(TIMEOUT):
            await driver

    # `not sink.chain` rather than `== ()` because the `len(...) == 1` above narrows the tuple's
    # length for mypy, which then reads a comparison with the empty tuple as non-overlapping.
    assert not sink.chain  # nothing of the closed episode landed on the new one
    assert installed == ["first", "second"]


async def test_terminal_yield_is_reverted() -> None:
    """Alg 1 L6-7: the fold happens before termination is tested, so the last yield counts.

    The Python realization yields every step normally and raises `StopAsyncIteration` on the
    next call, which costs one extra guard-gated pass with no value on it; the inverse of the
    final yield must still be in the chain.

    An effect whose *only* yield is its last one is the sharpest case, so it is driven too: an
    implementation that read "the pass that reported `done`" as the terminal yield and dropped
    the value before it would install nothing at all for that effect.
    """
    reverted: list[str] = []

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("first")
        yield lambda: reverted.append("terminal")

    async def single() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("only")

    sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _always, sink) is None
    assert len(sink.chain) == 2

    async with asyncio.timeout(TIMEOUT):
        await sink.run()
    assert reverted == ["terminal", "first"]

    lone = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(single, _always, lone) is None
    assert len(lone.chain) == 1
    async with asyncio.timeout(TIMEOUT):
        await lone.run()
    assert reverted == ["terminal", "first", "only"]


async def test_recovery_is_lifo_not_fifo(ledger: Ledger) -> None:
    """Def 17/18 + R-A: `g_n` first, `g_1` last, sequentially.

    The three inverses deliberately **mix sync and awaitable** and the awaitable ones sleep for
    different lengths, so a `gather`-based unwind (paper line 3296's reading, rejected in §1.3)
    produces `second, first, third` and fails rather than passing by luck. The ledger coming
    back balanced is Corollary 69 / Theorem 7 read over this one chain.
    """
    order: list[str] = []

    def sync_inverse(name: str) -> Inverse:
        def revert() -> None:
            order.append(name)
            ledger.release(name)

        return revert

    def slow_inverse(name: str, delay: float) -> Inverse:
        async def revert() -> None:
            await asyncio.sleep(delay)
            order.append(name)
            ledger.release(name)

        return revert

    async def effect() -> AsyncIterator[Inverse | None]:
        ledger.acquire("first")
        yield slow_inverse("first", 0.0)
        ledger.acquire("second")
        yield sync_inverse("second")
        ledger.acquire("third")
        yield slow_inverse("third", 0.05)

    sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _always, sink) is None
        await sink.run()

    assert order == ["third", "second", "first"]
    assert ledger.balanced()


async def test_bad_inverse_is_not_detected() -> None:
    """The unchecked witness (paper lines 3050-3055): a wrong inverse raises nothing.

    `ctx.effect` does not verify that the inverse reverts the effect it accompanies; the port
    inherits that obligation rather than closing it, and this test is what records the gap as a
    fact of the implementation instead of a sentence in a README.
    """
    world = {"open_handles": 0}

    async def effect() -> AsyncIterator[Inverse | None]:
        world["open_handles"] += 1
        yield lambda: world.__setitem__("open_handles", world["open_handles"] + 1)  # wrong way

    sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        assert await execute(effect, _always, sink) is None
        await sink.run()  # raises nothing at all

    assert world["open_handles"] == 2  # and the wrong state stands


async def test_execute_is_generic_over_its_guard() -> None:
    """Paper line 3101: one engine, two guards - the guard is a parameter, not a flag.

    The same `execute` is driven twice: once with the effect-level `armed` guard `arm` passes,
    and once with the component-level target-stability guard `reload` passes
    (`lambda: fiber.target == target0`). Both stop the loop at a step boundary, and neither
    needs a second loop. The two halves share no state at all, which is the point: all that
    changes between them is the callable passed as `guard`.
    """
    # The component-level guard: `reload`'s `lambda: fiber.target == target0`, tripped by the
    # environment moving under the fiber while its own iteration is running.
    reactive_steps: list[int] = []
    target = ["t0"]

    async def reactive_effect() -> AsyncIterator[Inverse | None]:
        for index in range(5):
            reactive_steps.append(index)
            if index == 1:
                target[0] = "t1"
            yield None

    async with asyncio.timeout(TIMEOUT):
        assert await execute(reactive_effect, lambda: target[0] == "t0", Accumulator()) is None
    assert reactive_steps == [0, 1]  # the guard was false before step 2

    # The effect-level guard: `arm`'s `lambda: armed`, tripped by a disposal.
    armed_steps: list[int] = []
    armed = True

    async def armed_effect() -> AsyncIterator[Inverse | None]:
        for index in range(5):
            armed_steps.append(index)
            yield None

    def armed_guard() -> bool:
        nonlocal armed
        if len(armed_steps) >= 3:
            armed = False  # what `dispose` does at Alg 1 Line 14
        return armed

    async with asyncio.timeout(TIMEOUT):
        assert await execute(armed_effect, armed_guard, Accumulator()) is None
    assert armed_steps == [0, 1, 2]


async def test_raise_keeps_partial_accumulator() -> None:
    """§4.4 Failure: an ordinary raise is **returned**, with the sink already complete.

    The iteration that raised has nothing to undo (paper line 2903), but every iteration before
    it does, and those inverses are in the caller's cell before the raise is reported - which
    is what lets the fiber route into UNLOADING and arrive at INACTIVE "having installed
    nothing" (Corollary 69).
    """
    reverted: list[str] = []
    boom = RuntimeError("port 8080 is already bound")

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("first")
        raise boom

    sink = Accumulator()
    async with asyncio.timeout(TIMEOUT):
        raised = await execute(effect, _always, sink)

    assert raised is boom
    assert len(sink.chain) == 1

    async with asyncio.timeout(TIMEOUT):
        await sink.run()
    assert reverted == ["first"]


async def test_cancellation_leaves_accumulator_complete() -> None:
    """OD-6: a `CancelledError` **propagates** and the sink holds everything installed.

    The cancellation arrives while the second iteration is suspended, so the first iteration's
    inverse is already in the cell: the cancelled task finishes cancelled rather than finishing
    with a result, and the partial chain is still applicable.
    """
    reverted: list[str] = []
    suspended = asyncio.Event()

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("first")
        suspended.set()
        await asyncio.sleep(TIMEOUT * 10)
        yield lambda: reverted.append("second")

    sink = Accumulator()
    driver = asyncio.ensure_future(execute(effect, _always, sink))
    async with asyncio.timeout(TIMEOUT):
        await suspended.wait()
    driver.cancel()

    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(TIMEOUT):
            await driver

    assert len(sink.chain) == 1
    async with asyncio.timeout(TIMEOUT):
        await sink.run()
    assert reverted == ["first"]


# =====================================================================================
# Algorithm 1 Lines 9-18: `arm`
# =====================================================================================


async def _settled(host: FakeHost) -> None:
    """Await the task `arm` just spawned, so "the effect has run" is not a guess.

    `arm` is synchronous and `execute` is a coroutine (footnote 2's lazy scheduling), so
    nothing has progressed when `arm` returns. `FakeHost.spawn` keeps every task it made, and
    the last one is this effect's.
    """
    async with asyncio.timeout(TIMEOUT):
        await host.tasks[-1]


async def test_effect_returns_before_first_step(host: FakeHost) -> None:
    """Alg 1 L18 + L17 + footnote 2: the handle comes back before any step has run.

    `arm` is synchronous, spawns through the `Spawn` it was handed (never `create_task`), and
    has already pushed `dispose` onto the caller's cell by the time it returns.
    """
    steps: list[str] = []
    raised: list[BaseException] = []

    async def effect() -> AsyncIterator[Inverse | None]:
        steps.append("stepped")
        yield None

    accumulator = Accumulator()
    dispose = arm(accumulator, effect, host.spawn, raised.append, label="late_starter")

    assert steps == []  # Line 18 returned before the callback's first step
    assert len(accumulator.chain) == 1  # Line 17 already happened, synchronously
    assert accumulator.chain[0] is dispose
    assert ("spawn", False) in host.calls  # spawned through the factory, not by `engine`

    async with asyncio.timeout(TIMEOUT):
        await dispose()

    # Disposed before it was ever scheduled: `armed` was flipped before the await (Line 14), so
    # the guard is already false at Line 4 and the effect is *never applied* - the arm-level
    # reading of `test_guard_false_at_entry_applies_nothing`.
    assert steps == []
    assert raised == []


async def test_dispose_is_idempotent(host: FakeHost) -> None:
    """Alg 1 L13: disposing twice applies the inverses once.

    "Firing twice would apply an inverse at a state no application of the effect produced"
    (paper line 3096). The disposal task is also tagged `undoing=True`, which is what keeps
    `Runtime.shutdown` from cancelling the task the inverses actually run in (§1.10c).
    """
    reverted: list[str] = []
    raised: list[BaseException] = []

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("reverted")

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="once_only")
    await _settled(host)
    assert reverted == []

    async with asyncio.timeout(TIMEOUT):
        await dispose()
        await dispose()
        await dispose()

    assert reverted == ["reverted"]
    assert ("spawn", True) in host.calls
    assert raised == []


async def test_no_step_taken_while_disposing(host: FakeHost) -> None:
    """Alg 1 L14-15: `armed` flips before the await, so the loop takes no further step.

    The effect is suspended inside its second iteration when `dispose` is called. That
    iteration finishes - a long await inside one step is invisible until the step completes,
    which is the author obligation §2.1 names - and the guard then stops the loop, so the third
    step never happens.
    """
    steps: list[int] = []
    raised: list[BaseException] = []
    in_flight = asyncio.Event()
    release = asyncio.Event()

    async def effect() -> AsyncIterator[Inverse | None]:
        steps.append(0)
        yield None
        in_flight.set()
        await release.wait()
        steps.append(1)
        yield None
        steps.append(2)
        yield None

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="slow_step")
    async with asyncio.timeout(TIMEOUT):
        await in_flight.wait()
    assert steps == [0]

    disposing = asyncio.ensure_future(dispose())
    await asyncio.sleep(0)  # let `dispose` reach Line 14 and flip `armed`
    release.set()

    async with asyncio.timeout(TIMEOUT):
        await disposing

    assert steps == [0, 1]
    assert raised == []


async def test_dispose_awaits_effect_in_flight(host: FakeHost) -> None:
    """Alg 1 L15: the in-flight step is awaited and its inverse is included in the unwind.

    `armed = False` only trips the guard at the next step boundary, so `dispose` must wait for
    the step already running and then revert what it installed - newest first.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    in_flight = asyncio.Event()
    release = asyncio.Event()

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("first")
        in_flight.set()
        await release.wait()
        yield lambda: reverted.append("second")

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="in_flight")
    async with asyncio.timeout(TIMEOUT):
        await in_flight.wait()

    disposing = asyncio.ensure_future(dispose())
    await asyncio.sleep(0)
    assert reverted == []
    release.set()

    async with asyncio.timeout(TIMEOUT):
        await disposing

    assert reverted == ["second", "first"]
    assert raised == []


async def test_dispose_abandons_a_step_that_never_finishes(host: FakeHost) -> None:
    """Alg 1 L15 is **bounded**: the canonical plugin shape cannot wedge a disposal (§2.9).

    "Yield the inverse, then loop until cancelled" is what §1.10c calls the canonical plugin
    shape, and it is a step that never finishes. An unbounded `await shield(task)` on Line 15
    therefore never reached Line 16 at all: `dispose()` hung for ever, the inverse the effect
    had **already yielded** never ran, and — one level up — every inverse behind this handle in
    the fiber's own LIFO chain was stranded with it, which is the failure §2.9 claims is closed
    and Theorem 73(2) forbids.

    Three things are asserted together, because the fix is worthless without all three: the
    disposal *returns*, the already-yielded inverse *runs*, and the abandonment is *reported*
    rather than swallowed (`EffectAbandoned`, which `lifo` then collects into `RecoveryFailed`
    and `Runtime.unload` records as the fiber's `"recovery"` outcome).
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    acquired = asyncio.Event()

    async def forever() -> AsyncIterator[Inverse | None]:
        acquired.set()
        yield lambda: reverted.append("released")
        await asyncio.Event().wait()  # loop until cancelled: this step never finishes
        yield lambda: reverted.append("unreachable")

    dispose = arm(Accumulator(), forever, host.spawn, raised.append, label="watcher", grace=0.05)
    stepping = host.tasks[-1]  # Line 11's task, before `dispose` spawns `recover`'s
    async with asyncio.timeout(TIMEOUT):
        await acquired.wait()
    await asyncio.sleep(0)

    with pytest.raises(EffectAbandoned) as refusal:
        async with asyncio.timeout(TIMEOUT):
            await dispose()

    assert reverted == ["released"]
    assert refusal.value.label == "watcher"
    assert refusal.value.grace == 0.05
    assert "watcher" in str(refusal.value)
    # The step was cancelled, not left running: that is what let Line 16 run at all, and it is
    # the same cancellation `Runtime.shutdown` performs on this very task (`run()` is spawned
    # with no `undoing=True`, so it is in the cancellable set).
    assert stepping.cancelled()
    # A cancelled step is not an iteration failure: `execute` re-raises a `CancelledError`
    # rather than returning it (OD-6), so nothing reaches `on_raise`.
    assert raised == []


async def test_a_step_finishing_inside_the_grace_still_contributes_its_inverse(
    host: FakeHost,
) -> None:
    """Line 15's bound does not change Line 15 for an effect whose step finishes.

    The pair to the test above, and the reason the wait is bounded-then-cancelled rather than
    cancelled outright: `armed = False` only trips the guard at the next step boundary, so an
    in-flight step that *does* finish must still run to its end and yield its inverse. A
    `task.cancel()` ahead of the wait would interrupt it instead and lose `"second"` — which
    is the paper's Line 15 given up for no gain, since the bound already closes the hang.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    in_flight = asyncio.Event()
    release = asyncio.Event()

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("first")
        in_flight.set()
        await release.wait()
        yield lambda: reverted.append("second")

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="slow", grace=TIMEOUT)
    stepping = host.tasks[-1]  # Line 11's task, before `dispose` spawns `recover`'s
    async with asyncio.timeout(TIMEOUT):
        await in_flight.wait()

    disposing = asyncio.ensure_future(dispose())
    await asyncio.sleep(0)
    release.set()
    async with asyncio.timeout(TIMEOUT):
        await disposing

    assert reverted == ["second", "first"]
    assert raised == []
    assert not stepping.cancelled()


async def test_nested_effect_composes_lifo(host: FakeHost) -> None:
    """Alg 1 L17 + Alg 5 L16, §2.5: **one creation-order LIFO chain**, not two cells.

    `apply` opens a pool and yields the inverse that closes it, then arms a nested effect that
    starts a worker - which is exactly what `Context.effect` does, since the `Context` holds no
    accumulator of its own and writes to the fiber's. Teardown must stop the worker **before**
    closing the pool; the paper's two-cell realization reverses those two.
    """
    trace: list[str] = []
    raised: list[BaseException] = []
    accumulator = Accumulator()

    def start_worker() -> Inverse:
        trace.append("worker up")
        return lambda: trace.append("worker down")

    async def apply_pool() -> AsyncIterator[Inverse | None]:
        trace.append("pool open")
        yield lambda: trace.append("pool closed")
        arm(accumulator, start_worker, host.spawn, raised.append, label="start_worker")

    async with asyncio.timeout(TIMEOUT):
        assert await execute(apply_pool, _always, accumulator) is None
    await _settled(host)

    assert trace == ["pool open", "worker up"]
    assert len(accumulator.chain) == 2

    async with asyncio.timeout(TIMEOUT):
        await accumulator.run()

    assert trace == ["pool open", "worker up", "worker down", "pool closed"]
    assert raised == []


async def test_failing_inverse_runs_the_rest(host: FakeHost) -> None:
    """§2.9: a raising inverse does not strand the inverses behind it.

    `lifo` runs every inverse in the chain, continuing past the raise, and reports the breach
    as a `RecoveryFailed` group - because the ones behind the failure ran at a state no
    application produced, which is outside Theorem 16's guarantee and has to be *said*.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    bad = RuntimeError("the socket was already closed")

    def failing_inverse() -> None:
        raise bad

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("first")
        yield failing_inverse
        yield lambda: reverted.append("third")

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="bad_inverse")
    await _settled(host)

    with pytest.raises(RecoveryFailed) as caught:
        async with asyncio.timeout(TIMEOUT):
            await dispose()

    assert reverted == ["third", "first"]
    assert caught.value.exceptions == (bad,)
    assert raised == []


async def test_dispose_completion_is_shared(host: FakeHost) -> None:
    """§2.1: disposal is a shared completion task, not a flag.

    Two callers reach the same handle. The first is cancelled while awaiting it, and that must
    strand nothing (the await is shielded, so the disposal task keeps running); the second must
    return only once the inverses have actually **run**, not once a flag has been cleared. A
    flag-based `if not armed: return` passes neither half.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_inverse() -> None:
        entered.set()
        await release.wait()
        reverted.append("reverted")

    async def effect() -> AsyncIterator[Inverse | None]:
        yield slow_inverse

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="shared")
    await _settled(host)

    first = asyncio.ensure_future(dispose())
    second = asyncio.ensure_future(dispose())
    async with asyncio.timeout(TIMEOUT):
        await entered.wait()  # the unwind is under way, inside the inverse

    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(TIMEOUT):
            await first
    assert reverted == []  # the cancelled caller did not finish the unwind...

    release.set()
    async with asyncio.timeout(TIMEOUT):
        await second
    assert reverted == ["reverted"]  # ...and it did not strand it either
    assert raised == []


async def test_dispose_unwinds_after_a_cancelled_effect_task(host: FakeHost) -> None:
    """OD-6 at the `arm` level: a cancelled effect task still has its inverses applied.

    **No §4.1 row covers this** (the matrix's OD-6 row is `execute`'s own cancellation and its
    §2.1 row is a cancelled *caller* of `dispose`), and it is the one place Algorithm 1 Lines
    15-16 are not enough as printed: `execute` re-raises a `CancelledError`, so `await task` in
    Line 15 raises, and a `recover` that then skipped Line 16 would strand every inverse the
    completed iterations produced - OD-6's "nothing installed is unrecoverable" broken by the
    function that exists to recover.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    suspended = asyncio.Event()

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("reverted")
        suspended.set()
        await asyncio.sleep(TIMEOUT * 10)

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="cancelled_effect")
    effect_task = host.tasks[-1]
    async with asyncio.timeout(TIMEOUT):
        await suspended.wait()

    effect_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(TIMEOUT):
            await effect_task

    async with asyncio.timeout(TIMEOUT):
        await dispose()

    assert reverted == ["reverted"]
    assert raised == []


async def test_callback_raise_reaches_on_raise_at_once(host: FakeHost) -> None:
    """§2.1: a raise from an armed callback reaches the fiber **when it happens**.

    `execute` returns the raise and `arm`'s own wrapper hands it to `on_raise` immediately, so
    the fiber takes §4.4's ordinary Failure route (`outcome` with origin `"iteration"`, then
    `host.divert(fiber, NoTarget)`) at the moment the callback failed. Without it an armed
    `ctx.effect` whose callback raised would leave the fiber ACTIVE with a silently broken
    effect and the error sitting in a completed task's return value until teardown re-raised it
    - where `unload` would read it as a *recovery* failure, which it is not.

    Three things are asserted together because each one is a different way to get this wrong:
    `on_raise` fires before anything is disposed; the task finishes with the exception as its
    **value** (so it is never an unretrieved task exception); and `dispose` does **not** re-raise
    it, while still withdrawing what the completed iterations installed.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    boom = ConnectionRefusedError("the upstream refused the connection")

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("pool closed")
        raise boom

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="start_client")
    effect_task = host.tasks[-1]
    await _settled(host)

    assert raised == [boom]  # at the raise, with nothing disposed yet
    assert reverted == []
    assert effect_task.result() is boom  # a value, not an exception state

    async with asyncio.timeout(TIMEOUT):
        await dispose()  # does not re-raise it...

    assert reverted == ["pool closed"]  # ...and does not lose what was installed
    assert raised == [boom]  # reported exactly once, at the raise


async def test_plain_callback_raise_reaches_on_raise(host: FakeHost) -> None:
    """§2.1 + §1.10a, for the degenerate shape: the worked example the design actually gives.

    `ctx.effect(start_server)` where `start_server` is a plain function that binds a port and
    returns the closer. The bind raises, so the raise happens at Line 2 - and it must take the
    same Failure route as a raise from inside an iteration, or the one example §1.10a offers
    for `on_raise` is the single case `on_raise` does not cover. The handle still comes back
    (Line 18 is synchronous and Line 17 already pushed it), and disposing it is a quiet no-op
    because nothing was installed.
    """
    raised: list[BaseException] = []
    boom = ConnectionRefusedError("port 8080 is already bound")

    def start_server() -> Inverse:
        raise boom

    accumulator = Accumulator()
    dispose = arm(accumulator, start_server, host.spawn, raised.append, label="start_server")
    effect_task = host.tasks[-1]
    assert accumulator.chain == (dispose,)
    await _settled(host)

    assert raised == [boom]
    assert effect_task.result() is boom

    async with asyncio.timeout(TIMEOUT):
        await dispose()
    assert raised == [boom]


async def test_reentrant_dispose_from_an_inverse_raises(host: FakeHost) -> None:
    """Alg 1 L13 / §2.1, one task over: an *inverse* that disposes its own effect.

    The inverses run inside `recover`'s task, so a `dispose()` from there awaits the task it is
    itself running in - the same hazard §1.1 names for the callback, and the worse of the two,
    because that task is tagged `undoing=True` and `Runtime.shutdown` is forbidden to cancel it
    (§1.10c): the hang outlasts the grace period and leaves the fiber UNLOADING for good.
    Identity catches it over both tasks, and `lifo` then reports it as what it is - a bad
    inverse (§2.9) - while still running the inverses behind it.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    handle: list[Dispose] = []

    async def self_disposing_inverse() -> None:
        await handle[0]()  # from inside the unwind this inverse is part of

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("outer")
        yield self_disposing_inverse

    dispose = arm(Accumulator(), effect, host.spawn, raised.append, label="self_undoer")
    handle.append(dispose)
    await _settled(host)

    with pytest.raises(RecoveryFailed) as caught:
        async with asyncio.timeout(TIMEOUT):
            await dispose()

    assert [type(failure) for failure in caught.value.exceptions] == [ReentrantDispose]
    assert "self_undoer" in str(caught.value.exceptions[0])
    assert reverted == ["outer"]  # the inverse behind the bad one still ran
    assert raised == []


async def test_reentrant_dispose_of_an_unlabelled_effect_invents_no_name(host: FakeHost) -> None:
    """§1.9: `arm`'s `label` is optional, so the refusal must render without one.

    `label=None` is `arm`'s own default and `ctx.effect`'s, so this is the common spelling, not
    an edge case. While `ReentrantDispose` took a non-optional `str`, §2.1's printed
    `raise ReentrantDispose(label)` was a strict-mypy error and `arm` substituted a placeholder
    label, which put a name of the engine's invention into the one message whose job is to name
    the component. The field is now `str | None` and this is the end-to-end check that nothing
    stands in for an absent label.
    """
    raised: list[BaseException] = []
    handle: list[Dispose] = []

    async def effect() -> AsyncIterator[Inverse | None]:
        await handle[0]()  # disposing itself, from inside its own callback
        yield None

    dispose = arm(Accumulator(), effect, host.spawn, raised.append)  # no `label=`
    handle.append(dispose)
    await _settled(host)

    assert len(raised) == 1
    refusal = raised[0]
    assert isinstance(refusal, ReentrantDispose)
    assert refusal.label is None
    message = str(refusal)
    assert "unlabelled effect" in message
    assert "None" not in message and "<" not in message
    assert "inside its own callback" in message

    async with asyncio.timeout(TIMEOUT):
        await dispose()  # and from outside its own task it still disposes


async def test_reentrant_dispose_raises_inside_the_eager_start(host: FakeHost) -> None:
    """The same refusal where the callback runs inside `arm` itself, before there is a handle
    to hold or a task to name: the callback reaches it through the caller's own cell."""
    raised: list[BaseException] = []
    accumulator = Accumulator()

    async def effect() -> AsyncIterator[Inverse | None]:
        own = accumulator.chain[0]()
        assert own is not None
        await own
        yield None

    arm(accumulator, effect, host.spawn, raised.append, label="self_disposer", eager=True)

    assert [type(exc) for exc in raised] == [ReentrantDispose]


async def test_reentrant_dispose_raises(host: FakeHost) -> None:
    """Alg 1 L13 / §2.1: `dispose()` from inside its own callback raises, never deadlocks.

    Awaiting the task it is itself running in can never resolve, and that case is the *first*
    call - `armed` is still true and nothing has been recorded - so a "running" flag set after
    `armed` is cleared would catch nothing. Task identity is the test, and it comes first.

    The `ReentrantDispose` leaves by the ordinary iteration-raise route: `execute` returns it
    and `arm` hands it to `on_raise` at the moment it happened (§4.4), which is why it shows up
    in the recorder rather than in a deadlocked await.
    """
    raised: list[BaseException] = []
    handle: list[Dispose] = []

    async def effect() -> AsyncIterator[Inverse | None]:
        await handle[0]()  # disposing itself, from inside its own callback
        yield None

    accumulator = Accumulator()
    dispose = arm(accumulator, effect, host.spawn, raised.append, label="self_disposer")
    handle.append(dispose)

    await _settled(host)

    assert len(raised) == 1
    assert isinstance(raised[0], ReentrantDispose)
    assert "self_disposer" in str(raised[0])

    async with asyncio.timeout(TIMEOUT):
        await dispose()  # and from outside its own task it still works


async def test_the_handle_drops_its_own_entry_once_recovery_has_run(host: FakeHost) -> None:
    """§11: Line 17's entry is discarded from the caller's accumulator once Line 16 has run.

    A completed disposal is `idΓ`: `dispose` is at-most-once and a later caller awaits the same
    finished task, so the entry can only re-apply nothing. Keeping it made the accumulator of a
    fiber that churns effects grow one entry per `ctx.effect` for the life of its episode, which
    is §9.9's `ctx.effect` half. The order asserted here is the whole claim — the entry is on
    the chain while the effect is live, gone after the recovery, and the inverse itself ran
    exactly once.
    """
    reverted: list[str] = []
    raised: list[BaseException] = []
    accumulator = Accumulator()

    async def effect() -> AsyncIterator[Inverse | None]:
        yield lambda: reverted.append("undone")

    dispose = arm(accumulator, effect, host.spawn, raised.append, label="churn")
    assert accumulator.chain == (dispose,)  # Line 17, while the effect is live
    await _settled(host)
    assert accumulator.chain == (dispose,)  # still there: nothing has been disposed

    async with asyncio.timeout(TIMEOUT):
        await dispose()

    assert reverted == ["undone"]
    assert len(accumulator.chain) == 0  # the entry is gone, and the cell was not reset
    assert accumulator.epoch == 0
    assert raised == []

    # At-most-once is unchanged by the discard, and a second call still returns.
    async with asyncio.timeout(TIMEOUT):
        await dispose()
    assert reverted == ["undone"]
    assert len(accumulator.chain) == 0


async def test_arming_and_disposing_in_turn_keeps_the_chain_bounded(host: FakeHost) -> None:
    """The §9.9 `ctx.effect`-churn measurement, at this unit: `arm` → `dispose` ≫ 1 time.

    One cell, many effects, each applied and then disposed before the next is armed. The chain
    holds one entry while an effect is live and none between, so what the cell carries is
    bounded by what is live rather than by how many effects have ever been armed.

    Each turn awaits the effect's own task before disposing it, because the guard is read once
    ahead of Line 2 (§2.1): a `dispose()` in the same turn as the `arm` trips that guard and
    the effect is never applied at all, so the chain would read bounded with nothing reverted.
    """
    reverted: list[int] = []
    raised: list[BaseException] = []
    accumulator = Accumulator()
    turns = 400

    for turn in range(turns):

        def effect(turn: int = turn) -> Inverse:
            return lambda: reverted.append(turn)

        dispose = arm(accumulator, effect, host.spawn, raised.append, label=f"turn{turn}")
        assert len(accumulator.chain) == 1
        await _settled(host)
        async with asyncio.timeout(TIMEOUT):
            await dispose()
        assert len(accumulator.chain) == 0

    assert reverted == list(range(turns))  # every inverse ran, in its own turn
    assert raised == []


async def test_a_handle_whose_inverse_raised_still_drops_its_entry(host: FakeHost) -> None:
    """§11: the discard runs on the raising path too, and the raise still reaches the caller.

    §2.9's bad inverse has already run by the time `lifo` groups its failure, so the handle is
    `idΓ` whichever way Line 16 ended: the entry goes, and `RecoveryFailed` leaves by the one
    channel it has, the awaited handle. Leaving the entry in place would keep a dead effect's
    closures alive to re-report a failure the disposer has already been told about.
    """
    raised: list[BaseException] = []
    accumulator = Accumulator()

    async def effect() -> AsyncIterator[Inverse | None]:
        def bad() -> None:
            raise RuntimeError("this inverse refused to revert")

        yield bad

    dispose = arm(accumulator, effect, host.spawn, raised.append, label="bad_inverse")
    await _settled(host)
    assert len(accumulator.chain) == 1

    with pytest.raises(RecoveryFailed):
        async with asyncio.timeout(TIMEOUT):
            await dispose()

    assert len(accumulator.chain) == 0
    assert raised == []  # the inverse's failure is a recovery failure, not an iteration raise
