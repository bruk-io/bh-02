"""The pure effect algebra (DESIGN.md §1.3, paper §3.1).

**Signature-only stub: U2 owns the bodies.** Every public type alias, constant and record is
written in full here, because every later unit annotates against them.

Two shapes this module fixes, both argued in §1.3:

- **The accumulator is a tuple, not a composed closure.** `fold` as
  `async def _(): await new(); await acc()` nests one closure per tracked effect, so applying
  it recurses once per inverse: measured on CPython 3.15, 900 nested inverses apply and 2000
  raise `RecursionError` before the first inverse runs, so a long-lived fiber past ~900
  tracked effects could never be torn down at all. The tuple makes `lifo` a loop and the
  bound irrelevant, and `fold` stays a pure total function over values, so Definition 18's
  associativity and Theorem 16's exactness are property-tested directly on it.
- **Recovery is LIFO-*sequential*, never concurrent.** Paper line 3296 is the one sentence
  suggesting parallel inverse application and it cannot be reconciled with Definition 18,
  Theorem 16 or the three prose LIFO statements (lines 770, 1849, 3222); concurrency is
  licensed only by Theorem 43, whose independence hypothesis is supplied and never checked.
  A `gather`-based unwind is X-10, off by default.

`Dispose` is declared here rather than in `engine` (§1.9) because `model.ContextLike.effect`
returns one and `model` has no `engine` row; it is identical to `Composite`, and `engine`
imports it from here.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterator
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

from cordis.errors import DeadContext, RecoveryFailed, StrayCancellation

__all__ = [
    "EMPTY",
    "IDENTITY",
    "Accumulator",
    "Callback",
    "Chain",
    "Composite",
    "Dispose",
    "Effect",
    "Inverse",
    "Shape",
    "advance",
    "compose_effects",
    "composite",
    "fold",
    "lifo",
    "read_callback",
    "unwind",
    "without",
]

type Inverse = Callable[[], None | Awaitable[None]]
"""`g : Γ → Γ` of Definitions 8/17 under R-B: the state is the live context, so an inverse
takes and returns nothing. Sync *or* async."""

type Composite = Callable[[], Coroutine[Any, Any, None]]
"""The accumulator `φ` / `recover` / `fiber.dispose` (Table 2, paper line 3016). Always
awaitable, because Algorithm 5 Line 26 is `await fiber.dispose()`."""

type Dispose = Callable[[], Coroutine[Any, Any, None]]
"""The handle Algorithm 1 Line 18 returns and `ctx.effect`/`ctx.set` hand back."""

type Effect = (
    Inverse | None | Awaitable[Inverse | None] | Iterator[Inverse | None] | AsyncIterator[Inverse | None]
)
"""`𝔈Γ` and `ℑΓ` through one type — the ad-hoc polymorphism of paper line 3053.

`Iterator`/`AsyncIterator` is `ℑΓ`; the other three are `𝔈Γ` through Definition 19's
degenerate embedding (eq. 19)."""

type Callback = Callable[[], Effect]
"""The `callback` of `ctx.effect(callback)` (Table 2)."""

type Chain = tuple[Inverse, ...]
"""Definition 18's accumulator `φ`, **as a value, newest first** (R-A)."""

Shape = Literal["aiterator", "iterator", "coroutine", "value"]
"""**Four members, one per branch of `read_callback`**, because `Effect` admits a sync
`Iterator` as well as an `AsyncIterator` and a plain generator has no `__anext__`: a
three-member `Shape` driven with `await anext(obj)` alone raises `TypeError` on every sync
generator a component writes."""

EMPTY: Chain = ()
"""`idΓ` as a value — Algorithm 1 Line 3's initial accumulator and Line 27's reset."""


async def IDENTITY() -> None:  # noqa: N802 - `idΓ` as a value, named as the constant it is
    """`idΓ` as a `Composite`, for the degenerate cases that need a callable."""
    return


def read_callback(result: Effect, /) -> tuple[Shape, Any]:
    """The dispatch of paper line 3053, as a pure classification of what `callback()` returned.

    Has `__anext__` → `"aiterator"`; has `__next__` → `"iterator"`; awaitable →
    `"coroutine"`; otherwise a plain inverse already in hand (eq. 19), `"value"`.
    """
    if hasattr(result, "__anext__"):
        return "aiterator", result
    if hasattr(result, "__next__"):
        return "iterator", result
    if hasattr(result, "__await__"):
        return "coroutine", result
    return "value", result


async def advance(shape: Shape, obj: Any, /) -> tuple[bool, Inverse | None]:
    """One step of either iterator shape, returning `(done, value)`.

    `await anext(obj)` under `StopAsyncIteration` for `"aiterator"`, `next(obj)` under
    `StopIteration` for `"iterator"`. It exists so `execute` has **one** loop over both
    shapes rather than two.
    """
    if shape == "aiterator":
        try:
            value = await obj.__anext__()
        except StopAsyncIteration:
            return True, None
        return False, value
    if shape == "iterator":
        try:
            value = obj.__next__()
        except StopIteration:
            return True, None
        return False, value
    raise AssertionError(
        f"advance steps the two iterator shapes, not {shape!r}: a {shape!r} is Definition 19's "
        f"one-step iterator, which the caller's own loop finishes in one step (`await obj` for a "
        f"coroutine, the value itself otherwise). Read the shape with read_callback and match on "
        f"all four, as engine.execute does."
    )


def fold(acc: Chain, new: Inverse | None, /) -> Chain:
    """Definition 18's `φ ∘ g`, **R-A**: a tuple *prepend*, so position 0 runs first.

    `new is None` returns `acc` unchanged (Algorithm 1 Line 6's `if value then`).
    """
    if new is None:
        return acc
    return (new, *acc)


def without(chain: Chain, inverse: Inverse, /) -> Chain:
    """`φ` minus one entry, **by identity** — the pure half of `Accumulator.discard` (§11).

    Dropping an entry is sound only where the entry has become `idΓ`, and that is the caller's
    premise, never this function's: §11 names the two places that hold it (a completed
    `arm` recovery, and O-Remove's already-retired child). Here it is one total function over
    values — `chain` unchanged when nothing matches, so a caller may discard twice.

    **The comparison is `is`, not `==`.** An `Inverse` is a closure, so `==` is identity for
    the entries the port pushes, but a *component-supplied* inverse may be any callable,
    including one with an `__eq__` of its own that reads equal to a sibling — and dropping the
    wrong entry loses an effect's undo, which is the one thing OD-6 forbids. Every occurrence
    goes: the entry is one object, and `arm`'s handles are at-most-once, so a cell holding one
    twice would run it once anyway.
    """
    if not any(entry is inverse for entry in chain):
        return chain
    return tuple(entry for entry in chain if entry is not inverse)


async def lifo(chain: Chain, /) -> None:
    """Apply `φ ∘ g₁ ∘ ⋯ ∘ g_k` (paper line 770) as an iterative loop, `g_k` first.

    The one place an inverse is performed and the one place an inverse's returned awaitable is
    awaited. It continues past a raising inverse and groups the failures as a `RecoveryFailed`,
    except for a `CancelledError`, which it never collects (§2.9).

    **A cancellation and ordinary failures in one chain lose neither.** §2.9 forbids one thing
    — putting a `CancelledError` in the group, where `BaseExceptionGroup` would turn a
    cancellation into a value the awaiting task returns normally — and requires one thing: that
    inverses which ran behind a failure, outside Theorem 16's guarantee, are *reported*. So the
    bare `CancelledError` is what propagates (a plain `except asyncio.CancelledError` still
    matches it) and the `RecoveryFailed` group is chained onto it as its `__cause__`, where a
    teardown's log still reaches it. The first cancellation is the one re-raised: a later one is
    the same cancellation arriving again, not a second event.
    """
    failures: list[BaseException] = []
    cancelled: asyncio.CancelledError | None = None
    for inverse in chain:
        try:
            result = inverse()
            if result is not None:
                await result
        except asyncio.CancelledError as exc:
            cancelled = cancelled if cancelled is not None else exc
        except BaseException as exc:  # noqa: BLE001 - §2.9: continue past a raise
            failures.append(exc)
    if not failures:
        if cancelled is not None:
            raise cancelled
        return
    group = RecoveryFailed(
        f"{len(failures)} of {len(chain)} inverses raised while reverting, so the inverses "
        f"behind each one ran at a state no application of their effect produced. Make the "
        f"inverse that raised total — revert only what its own step installed, and tolerate "
        f"being run against a state it did not install.",
        failures,
    )
    if cancelled is not None:
        raise cancelled from group
    raise group


async def unwind(chain: Chain, /) -> None:
    """`lifo` for a teardown, where a `CancelledError` is the host's only if the host asked.

    `lifo` cannot tell an inverse's own `CancelledError` (`t.cancel(); await t`) from a
    cancellation of the task it runs in, so it re-raises either and the ordinary failures ride
    along as a cause every caller drops. Here the task is asked: one that nobody cancelled
    since this unwind began raises a `RecoveryFailed` of the stray cancellation and every
    failure beside it.
    """
    task = asyncio.current_task()
    asked = 0 if task is None else task.cancelling()
    try:
        await lifo(chain)
    except asyncio.CancelledError as exc:
        if task is None or task.cancelling() > asked:
            raise
        stray = StrayCancellation("an inverse")
        stray.__cause__ = exc
        beside = exc.__cause__.exceptions if isinstance(exc.__cause__, RecoveryFailed) else ()
        raise RecoveryFailed(
            "an inverse let a CancelledError out while nothing was cancelling the teardown, so it "
            "did not finish and the inverses behind it ran at a state no application of their "
            "effect produced.",
            [stray, *beside],
        ) from None


def composite(chain: Chain, /) -> Composite:
    """`partial(lifo, chain)` — a `Chain` as the single awaitable Algorithm 5 Line 26 awaits."""
    return partial(lifo, chain)


@dataclass(slots=True, eq=False)
class Accumulator:
    """`ctx.dispose` / `fiber.dispose` as a mutable cell over a tuple (Table 2, line 3016).

    It is the **sink `engine.execute` writes into as each inverse is produced** rather than a
    value `execute` returns, which is what makes cancellation safe (§2.1).

    `epoch` is what separates one episode from the next: `fiber.ctx` is built once at
    instantiation and reused across episodes, so a `DeadContext` guard keyed on the fiber's
    state alone cannot tell a leftover background task of a closed episode from a live one.
    `arm` captures the epoch when the effect is armed and passes it back on every push; a push
    whose `epoch` no longer matches is refused with `DeadContext`, so a closed episode cannot
    install onto the next one's accumulator and the new episode never withdraws something it
    did not install — Corollary 69's per-episode exactness in both directions (OD-7).

    It lives here and not in `engine` so that `model.FiberLike` can type `dispose: Accumulator`
    without `model` importing a shell module.

    `disarms` counts the teardowns that have halted the effects armed on this cell
    (`disarm`). `engine.arm` reads it when an effect is armed and stops stepping once it has
    moved, so an effect armed **after** a teardown began, by a step still in flight, is not
    halted by it.

    **Keep `eq=False`.** The cell compares by identity and stays hashable, which is what the
    plain class §1.3 prints gives and what §1.10a rests on: "`fiber.dispose` is provably the
    same slot `ctx.effect` writes and Algorithm 5 Line 26 applies" is a claim about identity,
    and a generated `__eq__` over `(chain, epoch)` would make two *different* cells holding the
    same chain compare equal while setting `__hash__` to `None`, which a mutable cell does not
    want. `@dataclass` rather than a hand-written `__init__` only so the field defaults
    (`EMPTY`, epoch 0) read as Definition 49's fresh tuple does.
    """

    chain: Chain = EMPTY
    epoch: int = 0
    disarms: int = 0

    def push(self, inverse: Inverse | None, /, *, epoch: int | None = None) -> None:
        """`fold` — a prepend (R-A). A push carrying a stale `epoch` raises `DeadContext`.

        `DeadContext.__init__` takes `(fiber, state)` for its message and this cell holds
        neither: it is a bare `(chain, epoch)` pair with no back-reference to the fiber it
        belongs to, which is by design (§1.3 — it is what lets `model.FiberLike` type
        `dispose: Accumulator` without `model` importing a shell module, and `effects`' gate
        row is `["errors"]`). So `fiber` is `None` and `state` names the two epochs, which is
        the whole of what this cell can know and enough to tell a leftover task of a closed
        episode from a live one. The caller that does know the fiber — `Context.effect`, via
        `engine.arm` — is where the fiber's identity belongs in the message; see
        `upstream_issues`.
        """
        if epoch is not None and epoch != self.epoch:
            raise DeadContext(None, f"a closed episode (epoch {epoch}, now at epoch {self.epoch})")
        self.chain = fold(self.chain, inverse)

    def discard(self, inverse: Inverse, /) -> None:
        """Drop this cell's entry for `inverse` (`without`), by identity. Idempotent (§11).

        The one shrinking operation on the cell, and the two callers each hold the premise that
        makes it sound — the entry has become `idΓ`, so the chain's meaning is unchanged:
        `engine.arm` drops its own `dispose` once that handle's recovery has run (a second
        application awaits the same completed task), and `Runtime.remove` drops the entry
        `Context.use` pushed for a child whose O-Retire inverse is now the identity, because
        O-Remove's premise includes `τ_n = ⊤`. Without them an accumulator keeps one entry per
        `ctx.effect` and per `ctx.use` for the life of the episode, and those entries' closures
        keep the dead row, its context and its configuration reachable (§9.9's measurement).

        **It takes no `epoch`, and needs none.** `reset` empties the chain as it bumps the
        epoch, and every push of an `arm` handle pushes a *freshly built* closure, so an entry
        of a closed episode is absent from the live chain and a stale discard is inert by
        identity rather than by a comparison. A refusal would be worse than inert: a `remove`
        whose parent has since reloaded would raise where it must simply find nothing.

        **It cannot perturb an unwind in flight.** `run` and `lifo` read `self.chain` once and
        iterate the tuple they were handed; a discard rebinds the field to a new tuple, so
        every inverse the chain held when the unwind started still runs, in order.
        """
        self.chain = without(self.chain, inverse)

    def extend(self, chain: Chain, /) -> None:
        """Prepend a whole `Chain`, newest first.

        The incoming `chain` is the newer material (e.g. a nested effect's own accumulator
        folded onto its parent's), so it goes **ahead** of what this cell already holds.
        """
        self.chain = chain + self.chain

    async def run(self) -> None:
        """`await lifo(self.chain)` — an iterative loop, so teardown cost is linear."""
        await lifo(self.chain)

    def disarm(self) -> None:
        """Halt the iteration of every effect armed on this cell so far.

        "`fiber.dispose` initiates a fiber's effects concurrently" (paper line 3296), and
        initiating one disarms it (Algorithm 1 Line 14). The inverses are still applied one at
        a time, LIFO, so without this an earlier effect went on stepping while a later one was
        being reverted. A step in flight is not interrupted.
        """
        self.disarms += 1

    def reset(self) -> None:
        """Algorithm 5 Line 27 (`chain = EMPTY`) **and bump `epoch`**."""
        self.chain = EMPTY
        self.epoch += 1


async def _perform(callback: Callback, sink: Accumulator, /) -> None:
    """Perform `callback`'s whole `Effect`, pushing every step's inverse onto `sink`.

    Algorithm 1's loop with no guard and with the fiber's accumulator replaced by a local
    sink: Definition 9 has no guard, so every step the callback yields runs, in order,
    whatever of the four `Shape`s it is. The runtime's own guarded loop is `engine.execute`
    (§2.0), which this does not replicate; `compose_effects` is the one caller.

    The sink is §2.1's argument read at Definition 9: an inverse is recorded **before** the
    next step's await, so a step that raises or is cancelled leaves everything installed so
    far in `sink.chain` for `_compose` to revert, rather than discarding it with the
    half-built return value.
    """
    shape, obj = read_callback(callback())
    done = False
    value: Inverse | None = None
    while not done:
        match shape:
            case "aiterator" | "iterator":
                done, value = await advance(shape, obj)
            case "coroutine":
                done, value = True, await obj
            case "value":
                done, value = True, obj
        sink.push(value)


async def _compose(f: Callback, g: Callback, /) -> Inverse | None:
    """Definition 9's body: perform `g`, then `f`, over one shared chain.

    One sink for both halves *is* `s ∘ t`: every inverse prepends (R-A), so `f`'s land ahead of
    `g`'s and the composite applies `t` (the later effect's) first and `s` (the earlier
    effect's) after it.

    **A raise unwinds what the composite already installed, then propagates** — a host ruling
    the paper does not make, since Definition 9 has no failure case. The composite's only
    channel for its inverses is its return value, which a propagating exception destroys, so
    without the unwind `g`'s effects would stand with nothing able to revert them: OD-6's
    "nothing installed is unrecoverable" broken by the one function that exists to compose. A
    failure during the unwind itself is chained onto the original as its `__cause__`, so the
    raise the caller sees is still the one that stopped the composite.
    """
    sink = Accumulator()
    try:
        await _perform(g, sink)  # g first (Definition 9's `let (δ, s) = g(γ)`)
        await _perform(f, sink)  # then f, at the state g produced
    except BaseException as exc:
        try:
            await lifo(sink.chain)
        except BaseException as unwound:
            raise exc from unwound
        raise
    chain = sink.chain
    if not chain:
        return None
    if len(chain) == 1:
        return chain[0]
    return composite(chain)


def compose_effects(f: Callback, g: Callback, /) -> Callback:
    """`f ⋄ g` (Definition 9): perform `g` first, fold its inverse, then `f`.

    The composite inverse is `s ∘ t` with `s` (the earlier) applied **after** `t`. Exported
    because the monoid law (Theorem 10) is a tested property, not because the runtime needs
    it — `execute`'s fold *is* repeated `⋄`.

    The returned `Callback` performs nothing until its `Effect` — one coroutine, Definition
    19's degenerate one-step iterator — is awaited, so `read_callback` reads a composite as
    `"coroutine"` however the two halves were shaped.
    """
    return partial(_compose, f, g)
