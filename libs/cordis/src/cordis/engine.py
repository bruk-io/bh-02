"""Algorithm 1's shell (DESIGN.md §1.9, §2.1).

One engine, two guards (paper lines 3100-3101: the component level "reuses the same `execute`
with a guard that tests the stability of `fiber.target` instead of `armed`").

`engine` knows nothing of `Context` or `Fiber`: it is handed the `Accumulator` to write into
and the task factory to spawn with, and **it must never reach for `create_task`,
`ensure_future` or `TaskGroup` itself**. `Dispose` is declared in `effects` (so
`model.ContextLike` can name it without an `engine` row) and re-exported here, which is where
§1.9 lists it.
"""

import asyncio
from collections.abc import Callable, Coroutine
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Protocol

from cordis.effects import Accumulator, Callback, Dispose, Inverse, advance, read_callback, unwind
from cordis.errors import EffectAbandoned, RecoveryFailed, ReentrantDispose, StrayCancellation

__all__ = ["DISPOSE_GRACE", "Dispose", "Guard", "Spawn", "arm", "attempt", "execute", "landing"]

DISPOSE_GRACE = 1.0
"""Seconds Algorithm 1 Line 15 waits for a disarmed effect's in-flight step before cancelling.

The paper gives no number, because Algorithm 1 Line 15 is an unqualified "await" and the
paper's own Theorem 73(2) ("UNLOADING must be able to end") is stated over a model in which
every step terminates. In an asyncio port they cannot both hold: §1.10c's canonical plugin
shape — "yield the inverse, then loop until cancelled" — is a step that never terminates by
construction. So the wait is bounded and the step is cancelled on expiry, which keeps Line 15
for every effect whose step does finish (the paper's reading, and what
`test_dispose_awaits_effect_in_flight` pins) and keeps Line 26 able to end for the ones that
do not.

`1.0` is `Runtime.shutdown`'s own default grace, deliberately: both bound how long a teardown
waits for forward work that may never end. `arm` takes `grace` per effect for a step that is
legitimately slower."""

type Guard = Callable[[], bool]
"""The `guard` parameter: `armed` at the effect level, `fiber.target`'s stability at the
component level."""


@dataclass(slots=True, eq=False)
class _Step:
    """One armed effect's forward work, as what it registers once its fiber is leaving sees it.

    `episode` and `epoch` name the accumulator the effect was armed for, and which episode of
    it. `late` holds what the step registers after that accumulator stopped taking inverses;
    the effect's own recovery reverts it, and sets `landed` first, after which nothing more
    would.
    """

    episode: Accumulator
    epoch: int
    late: Accumulator = field(default_factory=Accumulator)
    landed: bool = False


_STEP: ContextVar[_Step | None] = ContextVar("cordis_step", default=None)
"""The armed effect whose callback is running in this task. `arm`'s two tasks set it, each in
its own copy of the context."""


def landing(episode: Accumulator, /) -> Accumulator | None:
    """Where a registration goes that `episode`'s fiber can no longer take, or `None`.

    Algorithm 1 Lines 15-16 wait for the step in flight and then apply what it did, so a
    `ctx.set`, `ctx.effect` or `ctx.use` of that step is part of it and is reverted with it.
    Anything else (a task with no step of this episode, a step already waited for or given up
    on) gets `None`, so OD-7's refusal of a leaving fiber stands.
    """
    step = _STEP.get()
    if step is None or step.landed or step.episode is not episode or step.epoch != episode.epoch:
        return None
    return step.late


class Spawn(Protocol):
    """The task factory, **a parameter and never a module-level call**.

    A callable `Protocol` rather than a `type` alias because it must be generic in the
    coroutine's result: `arm` spawns `execute`, whose result is `BaseException | None` and not
    `None`, and a non-generic `Callable[[Coroutine[Any, Any, None]], asyncio.Task[None]]` makes
    both the call and the result's use strict-mypy errors.
    """

    def __call__[T](
        self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False, eager: bool = False
    ) -> asyncio.Task[T]:
        """Spawn an owned task.

        `undoing=True` tags a disposal task, which `shutdown` must not cancel. `eager=True` runs
        the coroutine, inside this call, up to its first suspension.
        """
        ...


async def execute(
    callback: Callback, guard: Guard, sink: Accumulator, /, *, epoch: int | None = None
) -> BaseException | None:
    """**Algorithm 1 Lines 1-8**, plus §4.4's failure refinement (paper line 2903).

    **It writes each inverse into the caller-supplied `sink` as that inverse is produced and
    returns only the raise, if any.** It does not own, build or hand back a `Chain`. That is a
    deliberate change from Algorithm 1 Line 8's `return inverse` and it is what makes the whole
    chain cancellation-safe: a propagating `BaseException` returns no value, so a function that
    owned the accumulator as a local would discard every inverse the completed iterations
    produced and leave what they installed unrevertible for good — breaking Corollary 69 and
    contradicting OD-6's own guarantee that "nothing installed is unrecoverable".

    A `CancelledError` is **re-raised, never returned** (OD-6); an ordinary raise is returned,
    so `reload` can route it through §4.4's Failure path.

    Four implementation facts, each one §2.1's and each one load-bearing:

    - **The guard is consulted once before Line 2, and a raise at Line 2 is the iteration's
      raise.** §2.1 prints Line 2 as unconditional, and for the paper that is harmless: there,
      `callback()` builds an `ℑΓ` iterator and applies nothing, so Line 4's
      guard-before-every-step covers every step there is. The port's `"value"` shape breaks
      that, because calling a plain-function callback **is** the effect — so with Line 2
      outside the guard, a guard already false at entry applied the effect and then dropped
      the inverse it was holding (the `while not done and guard()` head never reaches
      `sink.push`). Installed, notified, and unrevertible by any chain: the one outcome OD-6
      forbids outright ("nothing installed is unrecoverable"), and the precise case §2.1's own
      "Guard before every step, including the first" bullet claims is closed *for all four
      shapes*. So the guard is read once as this function's first statement, which makes that
      claim true: a disarmed or stale effect is **never applied** for every shape, and the
      `"coroutine"` shape no longer builds a coroutine the loop will never await. On the open
      path nothing changes — `callback()` still runs before any step is taken, inside the
      `try`. For an async-generator *function* that only creates the
      generator object; for a plain function it is the whole effect, and the inverse is already
      in hand — so for the `"value"` shape **Line 2 *is* the step**, and a raise from it takes
      §4.4's Failure route like a raise from any other step: it is **returned**, not propagated.
      That is the one place §2.1's printed pseudocode is wrong about its own semantics, and
      §1.10a's worked example is exactly this shape — `ctx.effect(start_server)` where
      `start_server` binds a port and returns the closer. Propagating it would leave `arm`'s
      wrapper unreached, so `on_raise` would never fire, the fiber would read healthy with a
      silently broken effect, and the error would surface at teardown out of
      `shield(task)` — reported as a *recovery* failure, which it is not. All three are
      forbidden by §2.1's own "A raise reaches the fiber when it happens" bullet, and the same
      raise out of `reload`'s Line 15 would bypass `decide_reload_exit` and never reach
      `fiber.outcome`. A `CancelledError` at Line 2 is re-raised there for the same reason it
      is re-raised in the loop (OD-6).
    - **One loop over all four `Shape`s.** `"coroutine"` and `"value"` are Definition 19's
      degenerate one-step iterators (eq. 19), so they take Line 4's guard like any other shape
      rather than returning early: a guard already false applies them *never*, instead of
      applying and then reverting them — which the entry guard above is what makes true of the
      `"value"` shape, whose only step is Line 2 itself.
    - **The fold happens before termination is tested** (Lines 6-7), so the terminal yield
      still contributes its inverse. Python cannot report `(value, done)` in one call, so the
      realization is "yield every step normally, then raise `StopAsyncIteration` on the next
      call", which costs one extra guard-gated pass with no `value` on it — what Line 6's
      `if value then` already tolerates.
    - **`sink.push` sits outside the `try`.** A stale-epoch push is a `DeadContext` about the
      *caller's* episode, not a failure of this effect, so it propagates rather than being
      returned as this iteration's raise.

    It does not `aclose()` an abandoned iterator; §2.9 records that as a known gap, and
    `effects.lifo`/`composite` drive the same iterators without closing them either, so
    closing it here alone would be worse than closing it in neither place.
    """
    if not guard():
        return None  # Line 4 ahead of Line 2: for a "value" shape Line 2 IS the step, so a
        # callback() here would apply the effect and the loop head below would then drop the
        # inverse it is holding. Never applied beats applied-and-unrevertible (OD-6).
    try:  # Line 2 - and for a "value" shape Line 2 IS the step, so its raise is the iteration's
        shape, obj = read_callback(callback())
    except asyncio.CancelledError:
        raise  # OD-6: the host's, not an outcome. Nothing is installed yet, so `sink` is exact.
    except BaseException as exc:  # noqa: BLE001 - §4.4: the raise is the return value
        return exc  # a plain callback that cannot install is a Failure, not an engine error
    done = False
    value: Inverse | None = None
    while not done and guard():  # Line 4, consulted BEFORE every step
        try:
            match shape:
                case "aiterator" | "iterator":
                    done, value = await advance(shape, obj)  # Line 5, one loop, two shapes
                case "coroutine":
                    done, value = True, await obj  # eq. 19: ONE step, then done
                case "value":
                    done, value = True, obj  # eq. 19: already in hand
        except asyncio.CancelledError:
            raise  # OD-6: the host's, not an outcome. Every inverse so far is in `sink`.
        except BaseException as exc:  # noqa: BLE001 - §4.4: the raise is the return value
            return exc  # §4.4 Failure: `sink` keeps the partial chain
        sink.push(value, epoch=epoch)  # Line 6, R-A: prepend, runs FIRST
    return None  # Line 8


async def attempt(
    callback: Callback, guard: Guard, sink: Accumulator, /, *, epoch: int | None = None
) -> BaseException | None:
    """`execute` for a task the runtime owns, where a `CancelledError` has to be told apart.

    `execute` re-raises every `CancelledError` (OD-6). Only one the task was asked for is the
    host's: a component's own (a task it cancelled and awaited, a future somebody else
    cancelled) is its raise, returned like any other so that §4.4's Failure route takes it.
    Treated as the host's it wrote no outcome and left the target as it was, so the fiber
    loaded and raised for ever.
    """
    task = asyncio.current_task()
    asked = 0 if task is None else task.cancelling()
    try:
        return await execute(callback, guard, sink, epoch=epoch)
    except asyncio.CancelledError as exc:
        if task is None or task.cancelling() > asked:
            raise
        stray = StrayCancellation("a component's effect function")
        stray.__cause__ = exc
        return stray


def arm(
    accumulator: Accumulator,
    callback: Callback,
    spawn: Spawn,
    on_raise: Callable[[BaseException], None],
    /,
    *,
    label: str | None = None,
    grace: float = DISPOSE_GRACE,
    eager: bool = False,
    episode: Accumulator | None = None,
    leaving: Callable[[], bool] = lambda: False,
) -> Dispose:
    """**Algorithm 1 Lines 9-18.**

    Synchronous; spawns the task through `spawn` and returns `dispose`. It owns an `Accumulator`
    of its own for the effect's own inverses and pushes `dispose` onto the caller's
    `accumulator` (Line 17).

    **`eager=True` runs the callback at the call, up to its first suspension** (footnote 2's
    eager host), and `Context.effect` asks for it. The inverse takes its place in
    `accumulator` now, so the forward action must happen now too: deferred by a loop turn, it
    was applied after whatever the caller did next and still reverted after it, which is not
    LIFO (Theorem 16). A plain function and a plain generator are then applied whole before
    `arm` returns; a coroutine or an async generator as far as its first real `await`, and what
    follows runs beside the caller, where only independence orders it (Theorem 43). The
    default leaves even the first step to a later loop turn (footnote 2's lazy host), which is
    only sound for an effect whose inverse commutes with every other on the accumulator
    (`Context.use`).

    **`dispose` is pushed before the callback runs**, so an effect the callback itself arms on
    the same accumulator is newer and reverts first: what the callback opened before arming it
    is still there. Line 17 as printed pushes after an eager callback, which would revert them
    in the order they were applied.

    `on_raise` is how a raise from the callback **reaches the fiber at the moment it happens**
    rather than at disposal — whichever of the four `Shape`s the callback is, Line 2's own
    raise included. Reentrant disposal is detected by **task identity** before any flag is
    consulted, over **both** tasks `dispose` can await (the callback's and the unwind's: see
    `dispose`), and disposal is an at-most-once *shared completion task* every caller awaits,
    so a second caller returns only once the inverses have run and a cancelled first caller
    strands nothing.

    **`episode` is the fiber's accumulator**, for an effect whose `accumulator` is not it: one
    registered by a step that was still in flight when the fiber began to leave (`landing`).

    **An effect is disarmed by its own `dispose`** (Lines 13-14), once that coroutine runs, and by
    `Accumulator.disarm` on `episode`'s cell, which a teardown calls before it applies anything
    (paper line 3296). **A raise from a disarmed effect's step is not reported to `on_raise`**:
    the disposal awaiting that step (Line 15) raises it, after the inverses have run. So a
    step that fails while its fiber is being torn down fails the recovery, and only a raise from
    an armed effect fails the fiber's iteration.

    **A step's own `CancelledError` is not a raise once the effect is disarmed, or `leaving`
    answers that its fiber is**: the disposal, or the teardown around it, cancelled what the
    step was waiting on (a newer inverse cancelling its task, say).

    **`grace` bounds Line 15** (see `DISPOSE_GRACE`, which is its default and carries the
    ruling). An effect whose step never finishes is cancelled and the abandonment is raised as
    `EffectAbandoned`, because an unbounded Line 15 makes Algorithm 5 Line 26 unable to end.
    """
    armed = True  # Line 10
    mine = Accumulator()  # this effect's own inverses: the sink `execute` writes into
    owner = accumulator if episode is None else episode
    step = _Step(owner, owner.epoch)
    begun = owner.disarms
    unreported: BaseException | None = None  # a raise for the disposal to deliver
    done: asyncio.Task[None] | None = None  # the shared completion record
    running: asyncio.Task[Any] | None = None  # the callback's task, known from its first line

    def live() -> bool:
        """The guard: neither this handle nor a teardown of its fiber has disarmed it."""
        return armed and owner.disarms == begun

    async def run() -> BaseException | None:
        nonlocal running, unreported
        running = asyncio.current_task()
        _STEP.set(step)
        raised = await attempt(callback, live, mine)
        if isinstance(raised, StrayCancellation) and (not live() or leaving()):
            return None  # the teardown's doing, so nothing failed and nothing is reported
        if raised is not None:
            if live():
                on_raise(raised)  # §4.4 Failure, AT THE RAISE and not at disposal
            else:
                unreported = raised
        return raised

    async def recover() -> None:
        """Lines 15-16: await what is in flight, then apply its inverses, LIFO.

        **The unwind runs whatever ended the task**, which Algorithm 1's two bare lines leave
        out: `execute` re-raises a `CancelledError` (OD-6), so a cancelled effect task makes
        `shield(task)` raise here, and a plain `await task; await mine.run()` would skip the
        unwind and strand every inverse the completed iterations produced — the one thing
        OD-6's "nothing installed is unrecoverable" forbids. So the unwind is in a `finally`,
        and a captured cancellation is re-raised only when it was addressed to *this* disposal
        task (`task.cancelled()` tells the two apart: `shield` keeps this task's cancellation
        off the effect task).

        **Line 15's wait is bounded, and that is a host ruling the paper does not make**
        (`DISPOSE_GRACE` carries it). §1.10c's canonical plugin shape — "yield the inverse,
        then loop until cancelled" — is a step that never finishes, so an unbounded
        `shield(task)` here never reached the `finally` at all: Algorithm 5 Line 26 blocked for
        ever on this handle, the fiber stayed UNLOADING, `settle()` never returned, `remove`
        refused, and every inverse *behind* this one in the fiber's LIFO chain — `ctx.set`'s
        withdrawal among them — never ran. That is the failure §2.9 claims is closed and
        Theorem 73(2) forbids, at a reachable state.

        So: wait under `grace`, then cancel the step, then wait under `grace` again (an effect
        may swallow the cancellation, and the second bound is what keeps even that from
        blocking Line 26 for ever). `cancel()` is what makes the step's own `finally`s and the
        stranded inverses run. What is cancelled is the effect's forward work (`run()` is
        spawned with no `undoing=True`), never an inverse.

        The abandonment is **reported**, never swallowed: `EffectAbandoned` is raised after the
        unwind, `lifo` collects it and runs the inverses behind it, and `Runtime.unload` records
        it as the fiber's `"recovery"` outcome. The cost, stated once: a step interrupted this
        way no longer contributes its own inverse, so an **untracked** side effect of that one
        step is lost — everything it installed through `ctx.set`/`ctx.effect` is not, because
        those push synchronously at call time.
        """
        _STEP.set(None)  # an inverse is not the step its disposer happens to be in (OD-7)
        cancellation: asyncio.CancelledError | None = None
        abandoned: str | None = None
        try:
            try:
                async with asyncio.timeout(grace):
                    await asyncio.shield(task)  # Line 15 - awaits what is in flight
            except TimeoutError:
                abandoned = "did not finish the step it was in"
                task.cancel()
                try:
                    async with asyncio.timeout(grace):
                        await asyncio.shield(task)
                except TimeoutError:
                    abandoned = "ignored the cancellation of the step it was in"
                except asyncio.CancelledError as exc:
                    cancellation = exc
            except asyncio.CancelledError as exc:
                cancellation = exc
        finally:
            step.landed = True  # nothing registered from here on would be reverted
            try:
                # Line 16, iterative, LIFO, sequential. What the step registered after its
                # fiber stopped taking inverses is newer than what it yielded.
                try:
                    await unwind(step.late.chain + mine.chain)
                except RecoveryFailed as exc:
                    if unreported is not None:
                        raise exc from unreported
                    raise
            finally:
                # §11: Line 16 has run, so this handle is `idΓ` from here on - `dispose` is
                # at-most-once and a later caller awaits this same completed task - and the
                # caller's accumulator may drop its entry for it. It runs on the raising paths
                # too (a `RecoveryFailed` from an inverse, `EffectAbandoned`, a cancellation
                # addressed to this task): the recovery completed in all three, and the raise
                # still reaches whoever awaited the handle. Without it a fiber that churns
                # effects grows one completed-disposal entry per `ctx.effect` for the life of
                # its episode. No `epoch=` channel is needed or wanted here (see the Line-17
                # push below): the discard is by identity, and `reset` empties the chain, so an
                # entry of a closed episode is already absent.
                accumulator.discard(dispose)
        if cancellation is not None and not task.cancelled():
            raise cancellation
        if abandoned is not None:
            raise EffectAbandoned(label, abandoned, grace)
        if unreported is not None:
            raise unreported  # Line 15's "await task": the step failed with nobody else told

    async def dispose() -> None:
        nonlocal armed, done
        # Reentrancy, BY IDENTITY, before any flag - over **both** tasks `dispose` awaits.
        # `running` is §2.1's case: disposing from inside the callback. `done` is the same hazard
        # one task over: the inverses run inside `recover`, so an *inverse* that calls this
        # handle would fall through to `shield(done)` and await the task it is itself running
        # in. That one is the worse of the two, because `recover`'s task is tagged
        # `undoing=True` and `Runtime.shutdown` is forbidden to cancel it (§1.10c), so the
        # hang outlasts the grace period and leaves the fiber UNLOADING for good. `lifo` then
        # reports the raise as what it is - a bad inverse, §2.9 - and still runs the ones
        # behind it. `done is not None` guards the comparison because `current_task()` is
        # `None` when a coroutine is driven outside a task, which `None is None` would read as
        # a reentrant call.
        current = asyncio.current_task()
        if current is not None and (current is running or current is done):
            raise ReentrantDispose(label)  # §2.1 as printed; `label` may be `None` (§1.9)
        if done is None:  # the first caller
            armed = False  # Line 14 - BEFORE the await, so the guard trips at the next step
            done = spawn(recover(), undoing=True)  # a disposal task `shutdown` must not cancel
        await asyncio.shield(done)  # Line 13 - at most once, awaited by ALL callers

    # Line 17, R-A: dispose runs FIRST. **No `epoch=` on this push**, exactly as §2.1's
    # pseudocode prints it and §1.9 fixes the signature: `arm` has no channel for the caller's
    # *episode* epoch, and reading `accumulator.epoch` here would be inert by construction —
    # nothing between the read and this synchronous push can bump the cell, so the comparison
    # could never refuse. §1.3's "arm captures the epoch at the moment the effect is armed" and
    # §1.10a's "Context.effect catches the DeadContext from push" therefore have no realization
    # on this path; it is `reload` that passes `epoch=fiber.dispose.epoch` to `execute` (§2.5),
    # which `execute` does honour. Settled at the wave-3 integration and written into §1.3,
    # §1.10a and §4.1's OD-7 row: the refusal for `ctx.effect` is OD-7's **state** test, raised
    # by `Context.effect` **before** it calls `arm`. A refusal raised at this line would come
    # after `spawn`, leaving an armed effect running with its inverses in a `mine` nobody can
    # reach — unrevertible, which is the one thing OD-6 forbids — so `arm` gains no epoch
    # channel. Whether `ctx.effect` should also be per-episode (a `ContextVar` bound by `reload`
    # is the only mechanism that reaches an arbitrary caller) is recorded there as the owner's.
    accumulator.push(dispose)
    try:
        task = spawn(run(), eager=eager)  # Line 11 - footnote 2
    except BaseException:
        accumulator.discard(dispose)  # nothing was spawned, so there is nothing to revert
        raise
    return dispose  # Line 18 - synchronous return
