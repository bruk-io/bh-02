"""`Fiber` — Definition 49 (DESIGN.md §1.10b).

A `Fiber` reaches its runtime as a `model.HostLike` and its context as a `model.ContextLike`,
so this module has no edge to `context.py` or `registry.py` (R-E).

Construction is Definition 49's fresh tuple `⟨d, p, e, π, ∅, ⊥, Inactive⟩`. Algorithm 4 does
not spell the initialization out, but `refresh`'s Line 3 comparison is only correct if a fresh
fiber's `target` is already the ⊥ sentinel.

Four shapes this module fixes:

- **`Fiber` is a plain class with an `__init__`, never a dataclass.** A dataclass *field* typed
  `Callable` reads to mypy as a method, so `apply: Callback` fails `FiberLike`'s structural
  match with "expected settable variable, got read-only attribute" and the whole protocol then
  fails with it. A plain default and a `default_factory` both fail; assigning in `__init__`
  passes.
- **`parent` is a constructor argument, `ctx` is not.** `π` is a component of Definition 49's
  tuple, so it is fixed when the fiber is built and exposed read-only — no rule rewrites it
  (Lemma 59). It is `ContextLike | None` with **no default**, so every instantiation states a
  parent and the one row that has none states that: the **root marker**, the fiber
  `Runtime.root`'s context is built around, which Algorithm 6 Line 6 terminates the frame walk
  at. A root `Fiber` whose `parent` were its own context cannot be built in any order — the
  context needs the fiber and the fiber would need the context — and `context.py`'s walk
  already reads an unreachable parent as the chain's end, so the honest shape for the marker is
  the fiber with no `π` rather than a second `FiberLike` class in `registry.py`.
  The derived realization is Definition 23 and *not* part of that tuple: it is
  Algorithm 4 **Line 8**'s own write, and §1.10a prints that line as `fiber.ctx =
  self.derive_for(fiber)`, so `ctx` is settable here and `Runtime.instantiate` performs Lines
  7-9 as printed. `FiberLike.ctx` being a read-only *property* does not stand in the way of
  that (measured): a read-only protocol property is satisfied by a settable attribute or by a
  property with a setter, and only an assignment made *through the `FiberLike` protocol type*
  is refused — which is why `conftest.FakeHost.instantiate`, whose `instantiate` returns a
  `FakeFiber`, writes `own_ctx`, while `Runtime.instantiate` returns a `Fiber` and can write
  `fiber.ctx` directly. The write is **once**: §1.10b's "built once at instantiation and
  reused" is what the fiber's children rest on, so a second one is refused.
- **No host field.** `retire` is the one member that needs the runtime, and it reaches it
  through `self.ctx.host` — a `HostLike` call, as R-E requires, through the context Line 8
  derived for this fiber. §1.10b's field list has no host, and a constructor that took one
  would admit a fiber whose `retire` refreshed on a runtime its own context does not belong to.
- **`apply` and `ctx` both start at a value that raises**, naming the Algorithm 4 line that
  writes them, because the window between Lines 7 and 9 is `Runtime.instantiate`'s own and
  nothing else may observe a fiber in it. An `apply` that installed nothing would let a fiber
  reach ACTIVE having provided none of `p`, so Definition 76's totality would fail silently.

**This module closes no abandoned effect iterator, and there is nothing here it could close**
(the position DESIGN.md's gap at §2.9 asks U10 to state). A `Fiber` owns the accumulator cell
but never drives it: the iterators live in `engine.execute` and `effects.lifo`, which are the
two places that call `__anext__`, and `fiber.dispose.run()` is the one route from here into
either. So the choice between `aclose()` in both drivers and `aclose()` in neither stays
entirely with U2 and U8; `fiber.py` has no third driver to keep in step with them.
"""

import asyncio
from collections.abc import Generator
from typing import Any

from cordis.effects import Accumulator, Callback, Dispose
from cordis.keys import Key, NoTarget, Uid
from cordis.model import ContextLike, FiberState, Origin, Target, View

__all__ = ["Fiber"]

_SETTLED_STATES = (FiberState.INACTIVE, FiberState.ACTIVE)
"""The two states no transition is in flight at — Algorithm 5 Lines 30 and 18.

`LOADING` and `UNLOADING` are mid-transition by construction: `divert` writes each of them
together with the handle, in one await-free block.
"""


def _unbound_apply() -> None:
    """The `apply` of a fiber whose Algorithm 4 Line 9 never ran.

    It raises rather than installing nothing: a fiber reloaded with no component behind it
    would otherwise reach ACTIVE having provided none of `p`, so Definition 76's totality
    would fail silently. Raising routes it through §4.4's Failure path instead, where the
    outcome names the omission.
    """
    raise AssertionError(
        "this fiber's `apply` was never bound, so there is no component behind it. "
        "Build a Fiber through HostLike.instantiate, which binds "
        "`fiber.apply = spec.apply_for(fiber.ctx)` at Algorithm 4 Line 9."
    )


class Fiber:
    """`⟨d, p, e, π, σ, τ, θ⟩` (Definition 49) — the instantiation of a component.

    `state`, `committed`, `target`, `uid`, `inject`, `inertia` and `dispose` are public by
    Table 2, so cordis's own tests reach them without touching a `_name` (`under-exposed-access`
    binds the tests too).
    """

    uid: Uid
    inject: frozendict[Key[Any, Any], Any]
    provide: frozenset[Key[Any, Any]]
    name: str
    apply: Callback
    state: FiberState
    dispose: Accumulator
    committed: View | None
    target: Target | NoTarget
    inertia: asyncio.Task[None] | None
    outcome: BaseException | None
    origin: Origin
    retired: bool
    enrolment: Dispose | None

    def __init__(
        self,
        *,
        uid: Uid,
        inject: frozendict[Key[Any, Any], Any],
        provide: frozenset[Key[Any, Any]],
        name: str,
        parent: ContextLike | None,
    ) -> None:
        """Definition 49's fresh tuple — Algorithm 4 **Line 7** and nothing beyond it.

        `state=INACTIVE`, `target=NoTarget`, `committed=None`, `dispose=Accumulator()` (chain
        `EMPTY`, `epoch` 0), `inertia=None`, `outcome=None`, `origin="none"`, `retired=False`.
        `ctx` is written by Line 8 and `apply` by Line 9; until they are, both raise rather
        than answering with something a rule never produced.

        `enrolment` starts `None` — the entry on the parent's accumulator does not exist until
        `Context.use` has armed the effect that will insert this row, and the root marker
        never gets one (§11, `model.FiberLike.enrolment`).

        `parent` has no default: `None` is the **root marker**'s honest `π` and must be written
        out, so a forgotten argument is a `TypeError` here rather than a row that reads as the
        chain's end to Algorithm 6.
        """
        self.uid = uid
        self.inject = inject
        self.provide = provide
        self.name = name
        self.apply = _unbound_apply
        self.state = FiberState.INACTIVE
        self.dispose = Accumulator()
        self.committed = None
        self.target = NoTarget
        self.inertia = None
        self.outcome = None
        self.origin = "none"
        self.retired = False
        self.enrolment = None
        self._parent = parent
        self._ctx: ContextLike | None = None

    def __repr__(self) -> str:
        return f"Fiber(uid={self.uid}, name={self.name!r}, state={self.state}, retired={self.retired})"

    @property
    def parent(self) -> ContextLike:
        """`π` via `fiber.parent.fiber.uid` — fixed at construction, never rewritten.

        It raises for the **root marker**, the one row with no `π`: `FiberLike.parent` is typed
        `ContextLike`, and Algorithm 6's frame walk reads a parent it cannot reach as the end of
        the chain (`context.py`'s `_parent_fiber`), which is what makes the marker the root
        without a root predicate on either protocol.
        """
        if self._parent is None:
            raise AssertionError(
                f"fiber #{self.uid} ({self.name!r}) has no parent context: it is a root "
                "marker, and Algorithm 6's frame walk ends there. Every fiber "
                "HostLike.instantiate builds has the context it was instantiated on."
            )
        return self._parent

    @property
    def ctx(self) -> ContextLike:
        """The derived realization (Definition 23), written once by Algorithm 4 Line 8."""
        if self._ctx is None:
            raise AssertionError(
                f"fiber #{self.uid} ({self.name!r}) has no derived context, so Algorithm 4 "
                "Line 8 never ran. Build a Fiber through HostLike.instantiate, which writes "
                "`fiber.ctx = on.derive_for(fiber)` before it binds `fiber.apply`."
            )
        return self._ctx

    @ctx.setter
    def ctx(self, ctx: ContextLike, /) -> None:
        """Algorithm 4 Line 8's own write — **once**, which is what makes it reusable.

        §1.10b's "built once at instantiation and reused" is a guarantee the fiber's children
        rest on: they hold the context derived from this one, and Algorithm 7 rewrites a live
        context's tables *in place* (`Context.rewrite`, eq. 64) for exactly that reason. A
        second derivation would hand them a sibling nothing ever wrote to, so the write is
        refused rather than silently replacing it.
        """
        if self._ctx is not None:
            raise AssertionError(
                f"fiber #{self.uid} ({self.name!r}) already has its derived context, and "
                "Algorithm 4 Line 8 runs once: its children hold the context derived from "
                "this one. To re-scope a live fiber use Runtime.rewrite_context, and to "
                "replace it build a new Fiber (the loader's revision composite)."
            )
        self._ctx = ctx

    @property
    def failed(self) -> bool:
        """`outcome is not None` — the FAILED *view* (R-G), never a lifecycle state."""
        return self.outcome is not None

    def __await__(self) -> Generator[Any, None, Fiber]:
        """Algorithm 5 Line 25's `f.await()`.

        **It loops until no transition is in flight** — `inertia is None` *and* the state is
        settled (INACTIVE or ACTIVE) — rather than awaiting the handle it first saw: a
        dependent that chains unload→reload *replaces* `fiber.inertia` with a new task (Line
        34), so awaiting the captured handle would return while the dependent is mid-reload and
        let the provider run its inverses underneath it.

        **Each turn of that loop awaits `asyncio.shield(inertia)`.** Without the shield,
        cancelling any one waiter cancels the transition every other waiter is watching:
        `Task.cancel` cancels the future the task is blocked on, and a bare `await inertia`
        blocks on the transition itself. Line 25's drain awaits every notified dependent.

        A failure escaping the transition **propagates to the waiter**, which is what Line 25's
        drain classifies: `gather(..., return_exceptions=True)` re-raises a `CancelledError` at
        the end of `unload` and records anything else as a `"recovery"` outcome (§2.5), and
        both arms are unreachable unless a dependent's `__await__` raises.
        """
        return self._wait_until_settled().__await__()

    async def _wait_until_settled(self) -> Fiber:
        """`__await__`'s body: the chain-following, shielded wait.

        **A fiber that is not yet a row is given one turn first.** `ctx.use` arms the O-Insert
        as a task, so the fiber it has just returned is INACTIVE with no transition and is not in
        `F_γ`: read as it stands, `await ctx.use(c)` returned at once with `c` never begun. One
        turn runs the armed callback, which was scheduled ahead of this waiter. A row, and a
        retired fiber, are read at once.
        """
        idle = self.inertia is None and self.state is FiberState.INACTIVE and not self.retired
        if idle and all(row is not self for row in self.ctx.host.rows()):
            await asyncio.sleep(0)
        while True:
            inertia = self.inertia
            if inertia is None and self.state in _SETTLED_STATES:
                return self
            if inertia is None:
                # Unsettled with no handle. The shell never leaves a fiber here across an
                # await — `divert` writes the state and the handle in one await-free block,
                # and both transition bodies settle in an await-free `finally` (§2.5) — so
                # this yields once and looks again rather than deciding anything. A caller
                # that writes LOADING or UNLOADING without a handle spins here instead of
                # being told so: the loop has nothing it could report, since that state is
                # indistinguishable from the window it exists to tolerate.
                await asyncio.sleep(0)
                continue
            was_pending = not inertia.done()
            # A fresh shield per turn and per waiter: cancelling this waiter must never cancel
            # the transition the other waiters are watching.
            await asyncio.shield(inertia)
            if not was_pending:
                # An already-finished handle still recorded. Its failure, if any, was just
                # re-raised; awaiting a done task suspends on nothing, so yield rather than
                # spin the loop against an unchanged field.
                await asyncio.sleep(0)

    def retire(self) -> None:
        """O-Retire: set `retired` and call `refresh`. Unconditional on state (paper line 1757).

        **`retired` is written first, and that order is the whole of it**: `refresh` recomputes
        `decisions.target_view`, whose first line is `if retired: return NoTarget`. Refreshing
        before the write recomputes the live target of a fiber that still reads as un-retired,
        so Line 3 answers `"none"` for an ACTIVE fiber and the one operation that takes a fiber
        out of service does nothing at all.

        **`refresh`, not `divert`**: with `τ` set, `target_view` yields ⊥ anyway, so one path
        serves. `divert` is for §2.4's O-Retire *closure*, which passes ⊥ explicitly because it
        must not recompute. Nothing else is written here — the state, the target, the handle and
        the accumulator are Algorithm 5's own.

        The runtime is reached as a `HostLike` through this fiber's own context (R-E), which
        Line 8 wrote before anything could hold the fiber to retire it.

        **Monotone** — there is deliberately no API that writes it back (Lemma 59(5); §4.4
        Configuration: Theorem 80 "rests on a fiber an accumulator retires staying retired").
        Re-enabling is the loader's revision composite, which builds a **new** `Fiber`.
        """
        self.retired = True
        self.ctx.host.refresh(self)
