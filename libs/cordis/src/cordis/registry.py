"""`Runtime` — Algorithms 3 and 5, the one store, the quiescence barrier (DESIGN.md §1.10c).

`Runtime` implements `model.HostLike` and is the only one of the three shell files with
concrete edges to the other two (R-E).

**The lifecycle must not use `asyncio.TaskGroup`**, which is the first thing a Python reviewer
reaches for. Two reasons, both load-bearing: a transition routinely **outlives the scope that
spawned it** (a `notify` from inside one fiber's step spawns another fiber's transition), and a
`TaskGroup` **cancels its siblings when one child raises**, which §4.4 forbids outright — "the
failure likewise stays on the fiber rather than propagating to its parent, leaving siblings
running" (paper lines 2911-2912). `spawn` instead adds to an owned task set and discards on
completion, which keeps a strong reference so no transition is garbage-collected mid-flight and
gives `shutdown` and `idle` something to enumerate.

Three readings this module settles, each recorded because the design leaves it open:

- **The root marker is not a registry row.** O-Insert's premise is `π ∈ dom(F_γ) ∪ {root}`
  (paper line 1747), which puts the root *outside* `dom(F_γ)`; `ctx.registry = dom(F_γ)` (Table
  2) is what `rows()` answers, so the marker is reachable as `Runtime.root.fiber` and through
  no enumeration. Nothing depends on the choice — the marker declares and provides nothing, so
  `plan_insert`, `candidates` and `quiet` all read it as inert — which is exactly why it is
  written down rather than left to be inferred.
- **"with uid cleared" (Table 2's O-Remove row) is the row being dropped.** `Uid` is an `int`
  with no null value, and the allocator is monotone, so a removed fiber's uid is never issued
  again: the name goes out of use, which is the whole observable content of clearing it. The
  `Fiber` object keeps its `uid` field, because a message about a removed fiber still has to
  name it.
- **`shutdown`'s "says so" is the state it leaves.** The printed signature returns `None` and
  the package logs nothing, so a teardown that outlives the grace period is reported by its
  fiber staying UNLOADING with its handle still in `inertia`, which `idle()` can still await
  and `inspection.explain()` renders. Nothing that is reverting is cancelled to tidy it away.

One limit of the "no escaping exception may leave `inertia` stale" guarantee, measured rather
than assumed: a transition task cancelled **before its first step** runs none of its own body,
because CPython raises a `CancelledError` thrown into a not-yet-started coroutine at the
coroutine's own entry, where neither `reload`'s handler nor `unload`'s `finally` exists yet. The
fiber is then left at the tag `divert` wrote with a finished handle in `inertia`, so `quiet` is
false for it although `settle()` returns. No in-package caller cancels a transition — nothing
cancels `fiber.inertia` from outside (§4.4's inertia: the landing alternative alone) — except
`shutdown`'s cancel-after-grace of a LOADING fiber's transition, a host escape hatch outside
the calculus, which reaches this case only with a grace too short for a spawned task to have
taken its first step. It is recorded here
because the only closes available are a state write from a done-callback (which cannot know
whether an unapplied accumulator is still in the store) or a second task per transition, and
both would buy less than they cost at the one call site that reaches the case.
"""

import asyncio
import contextlib
from collections.abc import Coroutine, Iterable
from collections.abc import Set as AbstractSet
from typing import Any

from cordis.coeffects import installed_at, realm_of
from cordis.context import Context
from cordis.decisions import (
    BindingTest,
    Reliance,
    binding_test,
    candidates,
    decide_refresh,
    decide_reload_exit,
    decide_unload_exit,
    provided,
    readers,
    realm_test,
    relied,
    resolve,
    target_view,
)
from cordis.effects import unwind
from cordis.engine import attempt
from cordis.errors import CordisError, ProvisionConflict
from cordis.fiber import Fiber
from cordis.keys import Key, NoTarget, Realm, Uid
from cordis.model import (
    Candidate,
    ContextLike,
    FiberLike,
    FiberState,
    HostLike,
    Instantiation,
    NotifyTest,
    Realms,
    Store,
    Target,
)

__all__ = ["Runtime"]


def _parent_fiber(fiber: FiberLike, /) -> FiberLike | None:
    """`π` as a fiber, or `None` when this row has no parent context to climb to.

    The root marker's `π` is `None` and reads as `None` through `FiberLike.parent`, which types
    the property as `ContextLike`; a row whose Algorithm 4 Line 8 never ran raises from
    `parent`, and that is the chain's end too. `context.py` needs the same answer for Algorithm
    6's walk and spells it out there: this is the registry's own copy because
    `under-exposed-access` forbids reaching into another module's `_names`.
    """
    try:
        parent: ContextLike | None = fiber.parent
    except AssertionError:
        # **`AssertionError` and nothing wider.** It is the one exception `Fiber.parent` raises
        # and it means exactly the chain's end — the root marker, which has no `π` at all, and
        # a row whose Algorithm 4 Line 8 never ran. A bare `except Exception` here answered
        # "no parent" for *any* failure of a foreign `ContextLike`, which would silently narrow
        # Algorithm 3's candidate set and `composition.affected`'s ownership test instead of
        # surfacing the fault.
        return None
    return None if parent is None else parent.fiber


def _resolved_realms(fiber: FiberLike, keys: frozenset[Key[Any, Any]], /) -> frozendict[Key[Any, Any], Any]:
    """`ρ` as the fiber's own context resolves it, restricted to `keys` (`ContextLike.realms`).

    A row whose context was never derived answers `frozendict()` — "isolates nothing", which is
    what `coeffects.realm_of` then reads as Definition 24's diagonal — rather than raising out
    of `notify` or `refresh`: one half-built row may not take down a notification round.
    """
    try:
        return fiber.ctx.realms(keys)
    except AssertionError:  # the one exception `Fiber.ctx` raises; see `_parent_fiber`
        return frozendict()


def _tags_of(fiber: FiberLike, keys: frozenset[Key[Any, Any]], /) -> frozendict[Key[Any, Any], object]:
    """`δ` **resolved through the parent chain**, which is what `Candidate.tags` means (§1.2b).

    eq. 64 holds because a delimiter is written on a context and inherited by every context
    derived from it, so projecting only locally-written tags would make every descendant
    dependent read as not owning and `composition.affected` would never separate anybody.
    `ContextLike.tag` is the resolved read, so one call per declared key is the projection.
    """
    try:
        ctx = fiber.ctx
    except AssertionError:  # the one exception `Fiber.ctx` raises; see `_parent_fiber`
        return frozendict()
    return frozendict({key: ctx.tag(key) for key in keys})


class Runtime:
    """The registry and the one mutable store. `dom(F_γ)` is enumerated through `ctx.registry`.

    The uid allocator is an instance field, not a module global: `itertools.count` is in the
    gate's `extra-impure` list and cordis's `import-time-side-effects` budget is zero.
    """

    def __init__(self) -> None:
        """Build the empty registry, the empty store and the root marker.

        The marker is the one `Fiber` built with `parent=None` (§1.10b: a root fiber whose
        parent context is its own cannot be built in any order), the root `Context` is built
        around it, and then `marker.ctx` is written — Algorithm 4 Lines 7-8 by hand, because
        there is no context to call `use` on yet.

        **The marker's state is ACTIVE**, which §1.10c requires and which is the honest tag:
        the root is loaded by definition and never transitions. `Fiber.__init__` writes
        INACTIVE, and OD-7 refuses `effect`, `set` and `use` on an INACTIVE fiber, so the
        bootstrap's first `root.use(...)` — which §2.4 licenses explicitly — would raise
        `DeadContext` against a freshly built marker. The alternative, exempting a parentless
        fiber inside `context`'s dead-state test, would weaken OD-7 for every root-level
        effect, and those effects' inverses are what `shutdown` has to run.
        """
        self._next_uid = 0
        self._rows: dict[Uid, Fiber] = {}
        self._store: Store = frozendict()
        self._owned: set[asyncio.Task[Any]] = set()
        self._undoing: set[asyncio.Task[Any]] = set()
        self._in_flight = 0
        self._waiters: list[asyncio.Future[None]] = []
        self._failures: list[BaseException] = []
        marker = Fiber(
            uid=self.fresh_uid(),
            inject=frozendict(),
            provide=frozenset(),
            name="<root>",
            parent=None,
        )
        root = Context(host=self, fiber=marker)
        marker.ctx = root
        marker.state = FiberState.ACTIVE
        self._marker = marker
        self._root = root

    def __repr__(self) -> str:
        return f"Runtime(rows={len(self._rows)}, bindings={len(self._store)}, transitions={self._in_flight})"

    # -- the root ---------------------------------------------------------------------------

    @property
    def root(self) -> Context:
        """The root `Context`, whose fiber is the root marker of Algorithm 6 Line 6."""
        return self._root

    # -- the one store ----------------------------------------------------------------------

    @property
    def store(self) -> Store:
        """The one live store (`HostLike.store`)."""
        return self._store

    def commit(self, store: Store, /) -> None:
        """Swap the whole store; see `model.HostLike.commit` for the rule this carries.

        Every mutation is a single await-free read-modify-write on `host.store` and no caller
        may hold a store value across an await: `Store` is an immutable `frozendict`, so a
        read-await-commit would silently drop any binding a concurrent provider installed in
        the window. Nothing in this module holds one across an await either — `reload` reads it
        twice in one synchronous block and `unload` reads it afresh for each `provided`.
        """
        self._store = store

    def rows(self) -> Iterable[FiberLike]:
        """`dom(F_γ)`, unfiltered by lifecycle state (paper line 1747).

        A tuple rather than the live view, so a caller iterating it while a notification round
        inserts or removes a row is not iterating a dict that changed size. The root marker is
        not among them (the module docstring says why).
        """
        return tuple(self._rows.values())

    def fresh_uid(self) -> Uid:
        """A uid from the instance counter: drawn fresh, never reused (paper line 3274)."""
        self._next_uid += 1
        return self._next_uid

    # -- Algorithm 4's construction half, O-Insert and O-Remove -----------------------------

    def instantiate(self, on: ContextLike, spec: Instantiation, /) -> Fiber:
        """Algorithm 4 Lines 7-9, the construction half `Context.use` delegates (R-E).

        The only place a `Fiber` is built, so the uid allocator has one caller, and **it
        registers no row**: putting the fiber in `F_γ` is O-Insert's conclusion, which
        Definition 52 says the primitive *takes*, so it is `insert`'s, called from inside
        `use`'s effect callback once the premise has been re-checked (§2.4).
        """
        fiber = Fiber(
            uid=self.fresh_uid(),
            inject=spec.inject,
            provide=spec.provide,
            name=spec.name,
            parent=on,
        )
        fiber.ctx = on.derive_for(fiber)  # Line 8
        fiber.apply = spec.apply_for(fiber.ctx)  # Line 9
        return fiber

    def insert(self, fiber: FiberLike, /) -> None:
        """**O-Insert's conclusion**: put the row in `F_γ`, after its premise has been re-checked.

        Separate from `instantiate` so §2.4's spelling — "re-check *then* insert" — can be
        written at all, and so a `use` whose callback never runs (a disarmed parent effect, a
        refused re-check) registers nothing: such a row would be INACTIVE, un-retired and
        never-refreshed, holding a provision claim `plan_insert`/`relied`/`quiet` all see and
        which `remove` could never drop, because O-Remove's `τ_n = ⊤` premise can never come to
        hold for it.

        The narrowing is this method's and is the one place the invariant "every row this
        runtime holds was built by this runtime's `instantiate`" is stated: `Context.use` holds
        the fiber only as a `FiberLike`, while the registry is typed `Fiber` so `notify` can
        answer `frozenset[Fiber]` (§1.10c's signature) without a cast at each read.
        """
        if not isinstance(fiber, Fiber):
            raise CordisError(
                f"{fiber!r} was not built by this runtime, so it cannot be inserted into its "
                "registry. Build every fiber through HostLike.instantiate, which is Algorithm 4 "
                "Lines 7-9 and the one caller of the uid allocator."
            )
        self._rows[fiber.uid] = fiber

    def remove(self, fiber: FiberLike, /) -> None:
        """**O-Remove**, the rule the shell previously had no realization of at all.

        It enforces the rule's four premises against the live row — `fiber.retired`, `state is
        INACTIVE`, `decisions.provided(store, uid)` empty, and no registered fiber whose
        `parent.fiber` is this one — and **drops the row from the registry**, raising a
        `CordisError` naming the unmet premise otherwise. Dropping the row *is* Table 2's "with
        uid cleared", per this module's own ruling above: the allocator is monotone, so the name
        goes out of use and no later fiber answers to it, while the `Fiber` object keeps its
        `uid` field so a message about a removed fiber can still name it. No field is written.

        Without it a retired INACTIVE fiber is only *vestigial*, and Lemma 62(2) excepts
        exactly "an O-Insert drawing the name `n` or claiming a key of `p_n`": because
        `decisions.plan_insert` quantifies over `dom(F_γ)` unconditionally on lifecycle state,
        the dead row's provision claim would stand forever, so `Loader.revise`, HMR's entry swap
        and `patch_isolation`'s reference path would every one of them raise `ProvisionConflict`.
        `Loader.revise` and `hmr.reload_modules` call it **children before parent**, which is
        the `∀m. π_m ≠ n` premise.

        **Its conclusion also releases the row, which is the whole of §11's ruling.**
        `Context.use` pushes one entry per call onto the **parent's** accumulator — the inverse
        Definition 52 installed — and that entry's closures reach the child `Fiber`, its
        `Context` and its whole configuration. O-Remove's premise includes `τ_n = ⊤`, and a
        retired fiber's O-Retire inverse is the identity (`retired` is monotone by Lemma 59(5)
        and `τ` is already ⊥, so the closure's two writes change nothing and the handle around
        them is at-most-once), so the entry may be discarded here without changing any
        semantics. Without that, a parent that churns rows keeps one entry per `ctx.use` for as
        long as it lives: 501 use → retire → remove cycles with a 50 KB configuration retained
        502 `Fiber`s and ~53 KB each (§9.9's measurement — the defect class that motivated the
        rewrite, a host whose undo stack grows per mount/retire).

        **The release is the conclusion, so it comes after every premise has held.** A `remove`
        that refuses must leave the entry exactly where it is: a live row with no inverse to
        retire it is Lemma 62(2)'s vestige, which §2.4's re-check-then-insert split exists to
        prevent. Clearing the field is half of it — the handle's own closure chain reaches back
        to this fiber, so the write is what lets the row go by reference count rather than only
        by the cyclic collector — and `Accumulator.discard` is by identity, so a parent that has
        reloaded since (Line 27's `reset` emptied its chain) simply has nothing to drop.
        """
        held = self._rows.get(fiber.uid)
        if held is not fiber:
            raise CordisError(
                f"fiber #{fiber.uid} ({fiber.name!r}) is not a row of this runtime, so there is "
                "nothing for O-Remove to drop. Remove the fiber the registry holds, which is "
                "the one HostLike.insert was given."
            )
        if not fiber.retired:
            raise CordisError(
                f"fiber #{fiber.uid} ({fiber.name!r}) is not retired, and O-Remove's premise is "
                "`τ_n = ⊤`. Retire it first (`fiber.retire()`, or dispose the `ctx.use` that "
                "instantiated it) and let the cascade settle."
            )
        if fiber.state is not FiberState.INACTIVE:
            raise CordisError(
                f"fiber #{fiber.uid} ({fiber.name!r}) is {fiber.state}, and O-Remove's premise is "
                f"`θ_n = Inactive`. Await the fiber (`await fiber`) or `await runtime.settle()` "
                "so its transition reaches a settled state first."
            )
        installed = provided(self._store, fiber.uid)
        if installed:
            names = ", ".join(sorted(key.name for key in installed))
            raise CordisError(
                f"fiber #{fiber.uid} ({fiber.name!r}) still provides {names}, and O-Remove's "
                "premise is `dom(σ_n) = ∅`. Its accumulator withdraws those bindings, so let "
                "its unload finish before removing the row."
            )
        children = self._children(fiber)
        if children:
            listed = ", ".join(f"#{row.uid} ({row.name!r})" for row in children)
            raise CordisError(
                f"fiber #{fiber.uid} ({fiber.name!r}) is still the parent of {listed}, and "
                "O-Remove's premise is `∀m. π_m ≠ n`. Remove children before their parent, "
                "which is the order `Loader.revise` and `hmr.reload_modules` use."
            )
        del self._rows[fiber.uid]
        # The release, which the docstring above carries: it is part of O-Remove's conclusion
        # rather than a helper of its own, because the write is to the *fiber* and a method
        # that mutates something other than `self` is a function given the wrong first
        # argument (DESIGN.md §3.2's convention). `enrolment` is `None` for a row no
        # `Context.use` armed an entry for, which `insert` having exactly one caller makes
        # unreachable for a row this package registered: it is the root marker (never a row)
        # and whatever a host that calls the public `insert` itself builds. `_parent_fiber` is
        # `None` at the chain's end, which such a row is.
        entry = fiber.enrolment
        if entry is not None:
            fiber.enrolment = None
            parent = _parent_fiber(fiber)
            if parent is not None:
                parent.dispose.discard(entry)

    def rewrite_context(self, ctx: ContextLike, /, **tables: Any) -> None:
        """The **only** caller of `Context.rewrite` (§1.10a).

        Algorithm 7 Lines 6 and 8 and §5.2.1's `metadata` change go through it, so the
        "loader-only" rule on the one `Context` mutator is enforced by the import graph rather
        than by a convention in prose.

        `ContextLike` carries no `rewrite` — the mutator is the concrete `Context`'s, and
        `registry → context` is the one-way concrete edge R-E permits — so a foreign
        `ContextLike` is refused here rather than silently ignored.
        """
        if not isinstance(ctx, Context):
            raise CordisError(
                f"{ctx!r} is not a cordis Context, so its tables cannot be rewritten in place. "
                "Algorithm 7's delimiter and isolation writes go through Runtime.rewrite_context "
                "on the context Algorithm 4 Line 8 derived for the entry's fiber."
            )
        ctx.rewrite(**tables)

    # -- Algorithm 3 ------------------------------------------------------------------------

    def notify(
        self,
        ctx: ContextLike,
        keys: AbstractSet[Key[Any, Any]],
        test: NotifyTest | None = None,
        /,
    ) -> frozenset[Fiber]:
        """**Algorithm 3**, with the three-argument form Algorithm 7 Line 18 requires.

        `test` is **constructed here when the caller passes none** —
        `decisions.realm_test(...)`, a closure over the *notifying* context's realm table,
        which is what Algorithm 3 Line 5 compares against and which no `NotifyTest` can see for
        itself. With that default, or a `binding_test` passed in, a row that declares **any**
        key resolving to one of the changed realms is refreshed too (`decisions.readers`); a
        test of the caller's own selects alone. Iterates the **whole** registry. Returns the
        fibers it refreshed "so that a caller can wait for them" (paper line 3140) — it does
        **not** wait.

        The membership half of Line 5 is `decisions.candidates`' own, so a substituted `test`
        (Algorithm 7 Line 18's `affected`) replaces the realm test alone. No traversal order is
        promised and no test may assert one: the rules are nondeterministic (paper lines
        1913-1917) and Theorem 80 guarantees order-independence of the *result*, not of the
        trace. `refresh` is synchronous and spawns at most one task per fiber, so the whole
        round completes before any spawned transition has necessarily progressed.
        """
        changed = frozenset(keys)
        if not changed:
            return frozenset()
        moved: frozenset[Realm] = frozenset()  # the realms a reader under another key sees
        if test is None:
            origin = ctx.realms(changed)
            test = realm_test(origin)
            moved = frozenset(realm_of(origin, key) for key in changed)
        elif isinstance(test, BindingTest):
            moved = test.realms
        rows = tuple(self._candidate(row) for row in self._rows.values())
        chosen = candidates(changed, rows, test) | readers(moved, rows)
        refreshed = frozenset(self._rows[uid] for uid in chosen if uid in self._rows)
        for fiber in refreshed:
            self.refresh(fiber)
        return refreshed

    def _provided_realms(self, fiber: FiberLike, /) -> dict[Key[Any, Any], frozenset[Realm]]:
        """The realms this fiber **provides** each of its installed keys at (paper line 3293).

        `decisions.provided`'s store pass with the realm kept, which is what Lines 19 and 25
        need and what `provided` alone cannot say: the realm a provision is reachable at is the
        one the context that issued the `set` resolves, and that context may be a derived child
        of `fiber.ctx` (`Impl.ctx`, §1.2b). Reading `fiber.ctx` instead left a provision
        installed through `ctx.isolate(k, r).set(k, v)` invisible to Line 5 (§10.1).

        It is the *context's* current reading and **not** the store slot the binding sits in,
        and the two are not always the same realm: a pinned install Algorithm 7's splice moved
        sits at `s₂` for good while its issuing context goes on resolving `s₁`. So Line 25's
        notify can miss a dependent of a spliced binding, as it misses the old realm's
        dependents once Line 8 has rewritten ρ'. Neither weakens the guard on L-Unload, which
        does not wait on whom this notify selected: `unload`'s drain waits on committed views and
        refreshes each row it finds there.

        **The withdrawal itself does not go through this reading**, and must not: `Context.set`'s
        inverse withdraws at `coeffects.installed_at` and notifies at the realm it withdrew
        from, which is the slot. That is the one place the divergence would otherwise strand a
        binding (§11).

        A context that cannot resolve (a half-built row, a double) contributes the diagonal,
        for `_resolved_realms`' reason: one binding may not take down a notification round.
        """
        held: dict[Key[Any, Any], frozenset[Realm]] = {}
        for impl in self._store.values():
            if impl.fiber.uid != fiber.uid:
                continue
            key = impl.key
            try:
                table: Realms = impl.ctx.realms(frozenset({key}))
            except AssertionError:  # the one exception a context raises; see `_resolved_realms`
                table = frozendict()
            held[key] = held.get(key, frozenset()) | {realm_of(table, key)}
        return held

    def _relying(self, fiber: FiberLike, /) -> tuple[Fiber, ...]:
        """The installed rows whose committed view names `fiber`: the witnesses of `relied_n`
        (Definition 54), read one row at a time through `decisions.relied`."""
        return tuple(
            row
            for row in self._rows.values()
            if relied(
                fiber.uid,
                (
                    Reliance(
                        uid=row.uid,
                        installed=row.state is not FiberState.INACTIVE,
                        committed=row.committed,
                        inject=frozenset(row.inject),
                        realms=frozendict(),  # `relied` reads none; `relied_coarse` does
                    ),
                ),
            )
        )

    def _candidate(self, row: Fiber, /) -> Candidate:
        """One registry row as Algorithm 3 Line 5 and Algorithm 7 Line 17 need it (§1.2b)."""
        declared = frozenset(row.inject)
        return Candidate(
            uid=row.uid,
            inject=row.inject,
            realms=_resolved_realms(row, declared),
            tags=_tags_of(row, declared),
        )

    # -- Algorithm 5 ------------------------------------------------------------------------

    def _active(self) -> frozenset[Uid]:
        """The ACTIVE uids — eq. 46's `σ_γ` is the union over ACTIVE fibers alone.

        A binding a LOADING or UNLOADING fiber still holds in the store therefore resolves no
        declaration, which is what makes a withdrawal visible to dependents one step before it
        happens (paper lines 3162-3163).
        """
        return frozenset(uid for uid, row in self._rows.items() if row.state is FiberState.ACTIVE)

    def _target_of(self, fiber: FiberLike, /) -> Target | NoTarget:
        """Algorithm 5 Line 2 — `target(γ, n)` (Definition 53) over the live state.

        `decisions.target_view` takes a key **set**, so `fiber.inject.keys()` is what it is
        handed: `FiberLike.inject` is a `frozendict`, a `Mapping` and not a `Set`, and handing
        it over directly is a strict-mypy error. `decisions.resolve` takes the mapping itself —
        only it needs the declared metadata, which is the split §1.7 intends.
        """
        declared = frozenset(fiber.inject)
        return target_view(
            retired=fiber.retired,
            inject=declared,
            realms=_resolved_realms(fiber, declared),
            store=self._store,
            active=self._active(),
        )

    def refresh(self, fiber: FiberLike, /) -> None:
        """**Algorithm 5 Lines 1-11**, synchronous: Line 2's `target_view`, then `divert`."""
        self.divert(fiber, self._target_of(fiber))

    def divert(self, fiber: FiberLike, target: Target | NoTarget, /) -> None:
        """**Algorithm 5 Lines 3-11** alone: write the target, then the inertia check and at
        most one spawn.

        Factored out because it has **two** callers — `refresh`, which computes the target
        first, and Algorithm 4's O-Retire closure, which passes ⊥ (§2.4) — and it is the only
        spawn point (paper footnote 2, lines 3244-3248). Routing both through it is what
        prevents the double unload the literal reading of Algorithm 4 Lines 5-6 produces: a
        transition in flight chains at its own exit instead of a second task being created and
        the same accumulator being applied twice.

        **`decide_refresh`'s `failed` argument is `fiber.origin == "iteration"`, never
        `fiber.outcome is not None`**. §1.7's `decide_refresh`, `Origin` and `Quiescence` rows
        all turn on the distinction, and `outcome is not None` withholds re-entry for ever from
        a fiber whose only failure was an inverse's — a healthy environment and a permanently
        dead fiber. No decision-level test can catch it: `decisions` is handed the flag.

        Line 4's write is **unconditional** once Line 3's guard passes (§2.5a L4), which is
        what gives §4.4's "`quiet` admits a failed fiber whatever its target view" content.

        **The `"unload"` branch stays unreachable from INACTIVE**, and no state test here is
        what keeps it so: Line 10 is L-Leave, whose premise is `θ = Active`, and the paper needs
        no guard because an INACTIVE fiber always has ⊥ recorded and Line 3 returns first. The
        implication is maintained at the one place that can break it — `reload`'s early return,
        which writes ⊥ — rather than by a precondition inside the function two callers share.

        **`installed` is the other half of that pairing, and it is an input to the decision
        rather than a guard here** (§11.2). Lines 6-8 are L-Begin, whose premise is
        `θ = Inactive`; Lines 9-11 are L-Leave, whose premise is `θ = Active` and which has no
        premise on the new target. So an installed fiber whose target moved to a *different*
        non-⊥ target takes L-Leave and re-enters `reload` from Lines 32-34, never a second
        L-Begin on top of an episode whose inverses have not run. `fiber.state is not INACTIVE`
        is Lemma 59(4)'s `installed_n`; at this point the tag is INACTIVE or ACTIVE, because
        LOADING and UNLOADING are written only together with an `inertia` the `in_flight`
        argument has already answered for.
        """
        refused = fiber.outcome if fiber is self._marker else None
        if isinstance(refused, ProvisionConflict) and refused.claimant is not None:
            # A `use` on the root refused at its re-check. The refused fiber carries the
            # conflict itself, and the marker is never reloaded or removed, so holding it here
            # would keep both fibers for ever (§11.27).
            fiber.outcome = None
        decision = decide_refresh(
            target=target,
            recorded=fiber.target,
            in_flight=fiber.inertia is not None,
            failed=fiber.origin == "iteration",
            installed=fiber.state is not FiberState.INACTIVE,
        )
        if decision == "none":
            return  # Line 3 — idempotence, which is what lets `notify` hand us the registry
        if decision == "record":
            fiber.target = target  # Line 4 — unconditional once Line 3's guard passes
            return  # Line 5 — the inertial no-op: the transition in flight sees this at its exit
        # **The task is created before any of the three writes**, which is what makes the two
        # halves of Lines 6-11 all-or-nothing. `spawn_transition` reaches
        # `asyncio.get_running_loop()`, which raises whenever `divert` is reached from outside
        # the loop's own thread — and `Fiber.retire()` → `refresh` → here is synchronous and
        # public, so a TUI or watcher thread calling `retire()` is the whole trigger. With the
        # tag written first, that `RuntimeError` left the fiber mid-transition for ever with
        # `inertia = None`: `await fiber` spun at 100% CPU, `refresh` answered "none" (the
        # recorded ⊥ equals the recomputed ⊥), `remove` refused a non-INACTIVE row, `shutdown`
        # could not clean it, and its binding and inverses stayed in the store — while
        # `settle()` still returned, because the quiescence count was never raised. With
        # nothing written, a later `notify`/`refresh` can still take the transition: `retired`
        # is already ⊤ and the recorded target is still the stale non-⊥ one, so `decide_refresh`
        # answers "unload" again. The reordering is unobservable on the success path — the block
        # is await-free and `create_task` does not run the coroutine until the next loop
        # iteration, so neither `reload` nor `unload` can read a field before it is written.
        if decision == "load":
            if target is NoTarget:  # `decide_refresh` answers "load" only at a non-⊥ target
                raise AssertionError(
                    "decide_refresh answered 'load' for a ⊥ target, which Lines 6-8 cannot mean: "
                    "L-Begin's premise is a non-⊥ target view."
                )
            loading = self.spawn_transition(self.reload(fiber, target))
            fiber.target = target  # Line 4
            fiber.state = FiberState.LOADING  # Line 7
            fiber.inertia = loading  # Line 8
            return
        unloading = self.spawn_transition(self.unload(fiber))
        fiber.target = target  # Line 4
        fiber.state = FiberState.UNLOADING  # Line 10 — L-Leave, out of service BEFORE the task
        fiber.inertia = unloading  # Line 11

    async def reload(self, fiber: FiberLike, target: Target, /) -> None:
        """**Algorithm 5 Lines 12-23**, run as a transition task.

        Line 13's snapshot is **passed in by `divert`**, not re-read: in the window between the
        spawn and this task's first line a provider can enter UNLOADING or a `set` inverse can
        withdraw a binding, and an in-flight `record` can rewrite `fiber.target` to ⊥. A re-read
        would then snapshot ⊥, the guard would compare ⊥ with ⊥ and *pass*, and `apply` would
        run in an unsatisfied environment where every `ctx[key]` raises — leaving the fiber
        permanently dead with a perfectly healthy environment (Theorem 70(1), Theorem 73).

        **The early return takes four writes and a re-decision, not two.** When `resolve` is
        `None`, or the live `target_view` no longer equals the target this task was spawned
        against, `apply` must not run — and the fiber goes back to Definition 49's fresh tuple:
        INACTIVE, **⊥**, `committed = None`, `inertia = None`, then `refresh`. Leaving the
        decided target recorded breaks two things at once: it is the only way to reach
        `divert`'s `"unload"` branch out of INACTIVE (a vacuous UNLOADING that drains and
        reverts nothing, with no rule behind it), and if a notify had already landed while this
        task was queued — writing the new target under `"record"` — the next `refresh` compares
        equal, answers `"none"`, and the fiber sits INACTIVE for ever with a satisfied
        environment.

        That `refresh` sits **past this coroutine's own handler**, in a `finally` guarded by a
        flag, never inside the `try`: `refresh` reaches `divert` and `spawn_transition`, so a
        raise from it inside the `try` would land in the arm that writes UNLOADING and spawns an
        `unload` — the very vacuous transition the ruling removes, reached by a second door —
        and would overwrite `inertia` if the re-decision had already set it. It cannot spin:
        `resolve` is `None` exactly when `target_view` is ⊥.
        """
        restart = False
        try:
            # Ahead of Line 13's reading and Line 14's block, so both see the store as it is
            # once the old children are down; a target that moved while this waited is caught
            # by the early return below. With nothing to reclaim this suspends on nothing.
            await self._reclaim(fiber)
            declared = frozenset(fiber.inject)
            realms = _resolved_realms(fiber, declared)
            active = self._active()
            store = self._store
            view = resolve(inject=fiber.inject, realms=realms, store=store, active=active)  # Line 14
            live = target_view(
                retired=fiber.retired, inject=declared, realms=realms, store=store, active=active
            )
            if view is None or live != target:
                # No L-Begin happens at all, so the fiber re-begins from INACTIVE.
                fiber.state = FiberState.INACTIVE
                fiber.target = NoTarget
                fiber.committed = None
                fiber.inertia = None
                restart = True
                return
            fiber.committed = view  # Line 14 — committed BEFORE Line 15 runs, in one block

            def left() -> bool:
                """A provider in the committed view has taken L-Leave, notified or not."""
                return any(impl.fiber.state is not FiberState.ACTIVE for impl in view.values())

            raised = await attempt(  # Line 15; Line 16 is a no-op (the one accumulator cell)
                fiber.apply,
                lambda: fiber.target == target and fiber.origin != "iteration" and not left(),
                fiber.dispose,
                epoch=fiber.dispose.epoch,
            )
            # An effect this episode armed may have raised while it loaded (`Context._failed`).
            # §4.4: that raise leaves `Reloading` for `Unloading` too, whatever the target view
            # has done since, and ACTIVE would be a failed fiber no rule could deactivate.
            failed = raised is not None or fiber.origin == "iteration"
            stale = left() or any(installed_at(self._store, impl) is None for impl in view.values())
            match decide_reload_exit(target=fiber.target, started_against=target, raised=failed, stale=stale):
                case "active":
                    fiber.state = FiberState.ACTIVE  # Line 18
                    held = self._provided_realms(fiber)
                    # Line 19, with Line 5's realm test read at the realms this fiber's own
                    # bindings occupy rather than at the realms its context resolves (§10.1):
                    # a provision installed through `ctx.isolate(k, r).set(k, v)` sits at `r`,
                    # and the realm test read at `fiber.ctx` rejects exactly the dependents
                    # that hold it — leaving them INACTIVE for ever with the composition quiet.
                    self.notify(fiber.ctx, frozenset(held), binding_test(held))
                    fiber.inertia = None  # Line 20 — AFTER the notify
                case "chain_unload":
                    # The first iteration's raise stands. A recovery failure carried from an
                    # earlier episode does not: left in place it would not withhold re-entry.
                    if raised is not None and fiber.origin != "iteration":
                        fiber.outcome = raised  # §4.4 Failure: the error, beside the state (R-G)
                        fiber.origin = "iteration"
                    fiber.state = FiberState.UNLOADING  # Line 22
                    fiber.inertia = self.spawn_transition(self.unload(fiber))  # Line 23
        except BaseException:
            # Await-free, so uninterruptible: `inertia` is never left stale, and a
            # `CancelledError` is never written as an outcome (OD-6). The task is created
            # before the two writes for the same all-or-nothing reason `divert` has — this
            # handler runs inside a task, so `get_running_loop()` cannot be the failure here,
            # but the ordering is one rule and not two.
            chained = self.spawn_transition(self.unload(fiber))
            fiber.state = FiberState.UNLOADING
            fiber.inertia = chained
            raise
        finally:
            if restart:
                self.refresh(fiber)

    async def _reclaim(self, fiber: FiberLike, /) -> None:
        """**O-Remove for the rows an earlier episode of `fiber` instantiated**, children first.

        Those rows were retired by the inverses `ctx.use` installed (Definition 52), and O-Remove
        is a rule of its own that nothing else would take for them. A new episode is an O-Insert
        at the same keys, which `∀m. p ∩ p_m = ∅` refuses while a retired row stands (Lemma
        62(2)): without this, a component that used a providing child could never reload. So it
        is taken here, at the next L-Begin, and a fiber that is not coming back keeps its retired
        children in `F_γ` for whoever orchestrates it to read and remove.

        A retired child that claims a key, itself or beneath it, is waited for, since its binding
        stands until its own unload ends; one that claims nothing is taken only if it is already
        down, so a child whose setup never returns holds up nobody who does not need its keys. A
        child whose transition was cancelled before it could finish stays, O-Remove's
        `θ_n = Inactive` never holding for it.
        """
        for child in self._children(fiber):
            if not child.retired:
                continue
            if self._claims_under(child):
                while (inertia := child.inertia) is not None:
                    await asyncio.wait((inertia,))  # raises nothing of the child's
                    if child.inertia is inertia:
                        break  # ended without handing on: nothing will move this fiber again
            if child.state is not FiberState.INACTIVE:
                continue
            await self._reclaim(child)
            if not self._children(child) and not provided(self._store, child.uid):
                self.remove(child)

    def _children(self, fiber: FiberLike, /) -> tuple[Fiber, ...]:
        """The rows `fiber` instantiated: `π_m = n`."""
        return tuple(row for row in self._rows.values() if _parent_fiber(row) is fiber and row is not fiber)

    def _claims_under(self, fiber: Fiber, /) -> bool:
        """Whether `fiber`, or a row beneath it, declares a provision."""
        return bool(fiber.provide) or any(self._claims_under(row) for row in self._children(fiber))

    async def unload(self, fiber: FiberLike, /) -> None:
        """**Algorithm 5 Lines 24-34**, run as a transition task.

        Line 25's drain sits **ahead of** the whole recovery rather than inside one inverse:
        `fiber.dispose` initiates a fiber's effects concurrently, and "a wait placed within one
        of them would leave the rest unordered" (paper line 3296).

        **The drain is the guard on L-Unload**, `¬relied_n` (Definition 54). Line 25's notify is
        as printed, but what is waited for is every installed row whose committed view names
        this fiber, not whom the notify selected (§11.15). The two differ wherever the store no
        longer says who holds a binding, and there the printed line lets the provider revert
        under a dependent that still names it (Theorem 70): a binding its provider withdrew, one
        Algorithm 7 spliced or whose realm it rewrote first, and a dependent whose transition
        ended (the host cancelled its load) by handing on to the next one. Each
        relying row is refreshed, since the change that unseated it need not have notified it,
        and its transitions are waited for one at a time: `asyncio.wait` neither raises what a
        transition raised nor cancels it when the waiter is cancelled. A relying row with
        nothing in flight after its refresh has no rule left that would move it (a failed
        fiber, or one whose transition was cancelled before it ran), so it is not waited for.

        Lines 26-34 run whatever the drain met, and 27-34 in an **await-free `finally`**, which
        is what makes UNLOADING able to end (Theorem 73(2)): an exception that left this
        coroutine first would leave the recovery unrun, the bindings in the store, `state` at
        UNLOADING and `inertia` set for ever, so `settle()` would never return.

        A cancellation of this task is the host's and is re-raised at the end (OD-6); a
        dependent's is its own, and an inverse's own `CancelledError` is that inverse's
        failure (`effects.unwind`). Anything else is recorded as a `"recovery"` outcome, which
        `decide_unload_exit` admits back into reload where an iteration failure does not (paper
        line 2909).

        **The fiber is not its own dependent** (§10.2). `k ∈ d_n ∩ p_n` is legal, and Line
        25's notify selects the fiber that issued it; `relied`'s `m ≠ n` is what keeps the
        drain from waiting on the task it runs in.

        **A cancellation out of Line 25's drain falls through to Line 26** (§10.3). Caught by
        the outer handler it skipped `fiber.dispose.run()` altogether while Line 27's `reset`
        ran anyway — the whole inverse chain discarded unrun, with the row reading exactly like
        a clean teardown and the store still holding what the fiber installed, which falsifies
        Corollary 69 and OD-6 ("nothing installed is unrecoverable"). Once the
        `CancelledError` is caught the task may await again, and `effects.lifo` handles a
        further cancellation per inverse. Line 27 is then conditional on Line 26 having run, so
        a chain that was *not* applied stays on the fiber with its epoch intact rather than
        being emptied: discarding it would make the loss invisible.
        """
        cancelled: asyncio.CancelledError | None = None
        unwound = False
        try:
            try:
                held = self._provided_realms(fiber)
                self.notify(fiber.ctx, frozenset(held), binding_test(held))  # Line 25
                while relying := self._relying(fiber):
                    for row in relying:
                        self.refresh(row)
                    handles = [row.inertia for row in relying if row.inertia is not None]
                    moving = {handle for handle in handles if not handle.done()}
                    ended = {handle for handle in handles if handle.done()}
                    if moving:
                        landed, _ = await asyncio.wait(moving, return_when=asyncio.FIRST_COMPLETED)
                        ended |= landed
                    for task in ended:
                        failure = None if task.cancelled() else task.exception()
                        if failure is not None and fiber.outcome is None:
                            fiber.outcome = failure
                            fiber.origin = "recovery"
                    if not moving:
                        break
            except asyncio.CancelledError as exc:
                # Recorded and **fallen through to Line 26**, never jumped past it.
                cancelled = cancelled if cancelled is not None else exc
            try:
                fiber.dispose.disarm()  # paper line 3296: every effect halts at once
                await unwind(fiber.dispose.chain)  # Line 26 — LIFO, sequential
            except asyncio.CancelledError as exc:
                cancelled = cancelled if cancelled is not None else exc
            except BaseException as exc:  # noqa: BLE001 - §2.9: a bad inverse is an outcome
                if fiber.outcome is None:
                    fiber.outcome = exc
                    fiber.origin = "recovery"
            unwound = True
        except asyncio.CancelledError as exc:
            cancelled = cancelled if cancelled is not None else exc
        finally:
            # Every line below is await-free, so nothing can interrupt the recovery's end:
            # Line 27 resets (and bumps the epoch), Line 28 discards AFTER Line 26 has run.
            if unwound:
                fiber.dispose.reset()  # Line 27
            fiber.committed = None  # Line 28
            chained = fiber.target
            exit_to = decide_unload_exit(target=chained, outcome=fiber.outcome, origin=fiber.origin)
            if exit_to == "inactive" or chained is NoTarget:
                # The second disjunct is implied by the first (`decide_unload_exit` answers
                # "inactive" at a ⊥ target) and carries no behaviour: it is what narrows
                # `chained` to a `Target` for Line 34.
                fiber.state = FiberState.INACTIVE  # Line 30
                fiber.inertia = None  # Line 31
            else:
                fiber.state = FiberState.LOADING  # Line 33
                # The chain's begin is counted HERE, inside the finishing task, so the
                # quiescence count never touches zero between the two transitions.
                fiber.inertia = self.spawn_transition(self.reload(fiber, chained))  # Line 34
        if cancelled is not None:
            raise cancelled  # OD-6: propagate, never an outcome

    # -- the one task factory ---------------------------------------------------------------

    def spawn[T](
        self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False, eager: bool = False
    ) -> asyncio.Task[T]:
        """The one task factory: generic in the result, adding to the owned set.

        `engine.arm` spawns a task whose result is `BaseException | None` and not `None`,
        which is why this is generic. The owned set keeps a strong reference so no transition is
        garbage-collected mid-flight and gives `shutdown` and `idle` something to enumerate.

        `undoing=True` tags a disposal task — `engine.arm` spawns one short-lived `recover` task
        per effect being disposed, and that task is where the inverses actually run, so
        `shutdown` must not cancel it.

        `eager` is stated either way, whatever task factory the host loop has (Textual sets
        `asyncio.eager_task_factory` on the loop it runs on). An effect's task starts inside
        this call, so that the effect is applied where it is armed (Theorem 16). A transition's
        never does: `divert` and `reload` write a fiber's state and `inertia` after spawning,
        and a transition that had already run would be overwritten and leave its fiber LOADING
        with nothing in flight.

        A coroutine no task took ownership of is closed before the refusal leaves: `divert`
        and `arm` build theirs at the call, so with no running loop (a `Fiber.retire()` or a
        `ctx.use` from synchronous code) it would otherwise be collected unawaited — a warning
        at an arbitrary later point, naming a frame whose caller is long gone.
        """
        try:
            task = asyncio.get_running_loop().create_task(coro, eager_start=eager)
        except RuntimeError:
            coro.close()
            raise
        self._owned.add(task)
        if undoing:
            self._undoing.add(task)
        task.add_done_callback(self._owned.discard)
        task.add_done_callback(self._undoing.discard)
        return task

    def spawn_transition(self, coro: Coroutine[Any, Any, None], /) -> asyncio.Task[None]:
        """`spawn` **plus the quiescence accounting, both halves of it**.

        It creates the task, raises the count and attaches the done-callback that decrements
        it — all three here and nowhere else. **No transition body counts anything** — every
        exit from `reload`/`unload`, cancellations and re-raises included, decrements once,
        because a task runs its done-callback exactly once however it finishes. A hand-written
        end-call would be wrong in both directions at once: `reload`'s handler re-raises *and*
        spawns `unload`, so an end-call there would be skipped on the raise path (the count
        leaks and `settle()` never returns) or paired with the chained `unload`'s own (the count
        double-decrements and `settle()` returns mid-transition).

        Two names rather than a flag so the distinction is visible at every call site: only
        these tasks are counted, which is what makes `settle()` agree with `decisions.quiet` by
        construction.

        The count is raised **after** the task exists and before the callback is attached,
        which is the same three steps in the one order that cannot leak: a task cannot run, so
        cannot run its done-callback, before this synchronous block ends, while `spawn` can
        raise (no running loop), and incrementing first would then leave a count nothing will
        ever decrement — a `settle()` that never returns again, reported as nothing.
        """
        task = self.spawn(coro)
        self._in_flight += 1

        def finished(task: asyncio.Task[None], /) -> None:
            """The **one** decrement, and the only place a transition's failure is recorded."""
            self._in_flight -= 1
            if not task.cancelled():
                failure = task.exception()
                if failure is not None:
                    # Retrieved here, so a dead transition never becomes a never-retrieved
                    # exception; `idle()` is where it reaches a caller.
                    self._record(failure)
            if self._in_flight == 0:
                waiting = tuple(self._waiters)
                self._waiters.clear()
                for waiter in waiting:
                    if not waiter.done():
                        waiter.set_result(None)

        task.add_done_callback(finished)
        return task

    def _record(self, failure: BaseException, /) -> None:
        """Keep a background task's failure for `idle()` to re-raise — **once**.

        Two recorders can see one failure: `spawn_transition`'s done-callback retrieves every
        transition's exception as that task finishes (which is what keeps a dead transition
        from becoming a never-retrieved exception when nobody is in `idle()` at the time), and
        `idle()`'s own `gather` returns the exception of a task it was awaiting. Appending it
        twice would make the next `idle()` re-raise a failure its caller has already handled,
        which is exactly what `idle()` taking the failure rather than keeping it exists to
        avoid — and `idle()` is called in a loop by any barrier that needs store stability
        (§4.2 step 4). Identity, not equality: two distinct failures may compare equal.
        """
        if not any(failure is held for held in self._failures):
            self._failures.append(failure)

    def _pending(self) -> tuple[asyncio.Task[Any], ...]:
        """The owned tasks still running, snapshotted (the set mutates as tasks complete)."""
        return tuple(task for task in self._owned if not task.done())

    # -- the quiescence barrier -------------------------------------------------------------

    async def settle(self) -> None:
        """Wait until no fiber-level transition is in flight — **exact, not polling**.

        `spawn_transition` is the only thing that moves the count, a future per waiter resolves
        when it returns to zero, and a transition that ends by starting another is accounted for
        before the count is re-read, because the chained `spawn_transition` runs *inside* the
        finishing task and `add_done_callback` fires a tick later.

        **The unit of quiescence is the fiber-level transition, and nothing else**, so
        `settle()` agrees with `decisions.quiet` by construction: `quiet` (eq. 49) reads fiber
        rows alone and can see no effect task. The consequence the test plan must honour is that
        an armed `ctx.effect` iterator is **not** counted, so store stability after `settle()`
        is not guaranteed and a suite that needs it awaits `idle()` as well.

        The loop re-reads the count after each wake rather than returning on the first
        zero-crossing, so a transition begun between the resolution and this coroutine's resume
        is waited on too.

        **It yields once unconditionally, before the count is read** (§11). With the bare
        `while` alone a zero count made this coroutine await nothing at all, so the natural
        barrier idiom `while not Inspection(rt).quiet(): await rt.settle()` — §1.10c makes
        `settle()` the barrier every §4.3 property is stated at — spun without ever letting the
        event loop run the armed O-Insert task it was waiting for, and wedged the loop instead
        of converging. The count is still the unit of quiescence; the yield only guarantees that
        a caller polling on `settle()` makes progress, which costs one loop turn on a hot path
        that is already awaiting a future in every non-trivial case.
        """
        await asyncio.sleep(0)
        while self._in_flight:
            waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._waiters.append(waiter)
            await waiter

    async def idle(self) -> None:
        """Await owned background work — transitions and armed effect iterators alike — and
        **re-raise the first failure**, so a dead task reaches the caller instead of becoming a
        never-retrieved exception.

        It re-snapshots, because awaiting one task routinely spawns another: an armed `use`
        callback inserts a row and refreshes it, which spawns a transition, which arms the
        child's effects. A cancellation is not a failure and is never re-raised here — a
        cancelled task is `shutdown`'s doing, not a dead one. The failure is **taken** when it
        is raised, so a suite that has handled one is not poisoned for every later `idle()`.

        An armed effect whose iterator never finishes — the canonical "yield the inverse, then
        loop until cancelled" shape — is owned background work by this definition, so `idle()`
        waits for it. That is what `settle()` exists not to do.
        """
        while True:
            pending = self._pending()
            if not pending:
                break
            results = await asyncio.gather(*pending, return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                    self._record(result)
        if self._failures:
            raise self._failures.pop(0)

    async def shutdown(self, *, grace: float = 1.0) -> None:
        """Retire the root's children, settle, and run the root's own inverses. A load still
        running after `grace` is cancelled. **Nothing that is reverting ever is.**

        Retiring is the two writes §2.4's O-Retire closure makes — `retired = True` then
        `divert(…, ⊥)` — rather than `Fiber.retire()`, which `FiberLike` does not carry;
        retiring the root's *direct* children is enough, because each one's accumulator holds
        the `ctx.use` inverses of its own children (Definition 52) and the cascade runs through
        them. The loop is synchronous and await-free on purpose: every child is out of service
        before anything below can block, so a hanging teardown cannot leave a sibling running.

        Past `grace`, only the transitions of LOADING fibers are cancelled: that is forward
        work, and the cancelled load chains into its own unload. An unload is never cancelled.
        Cancelling one ran a provider's inverses while a dependent was still tearing down
        (Theorem 70), and started a dependent's older inverses while a newer one was still
        running (Theorem 16). So a teardown that hangs leaves its fiber, and every provider
        waiting on it, UNLOADING when this returns, and it goes on if the inverse ever ends:
        an honest report rather than a clean state that is not one. The cancellation of a load
        is **outside the calculus** (§4.4 line 2893: "the rules never decline a deactivation")
        and is documented as a host escape hatch.

        **Then the root marker's own accumulator, which the retire loop does not reach, on
        every exit.** §1.10c's argument for the marker being ACTIVE is that the bootstrap may
        arm effects on `Runtime.root` — "those effects' inverses are what `shutdown` has to
        run" — and the only cell they land in is `marker.dispose`. It runs **last**, which is
        the order a bootstrap wants (its resources outlive the composition they were opened for)
        and the order LIFO gives within the cell itself; the `ctx.use` handles in the same cell
        are reached by it too and are no-ops by then. It is **past** the grace block rather
        than inside it, because the composition that fails to settle is the one most likely to
        be holding a root-level resource. It is spawned as a transition, waited for `grace` and
        left running past it, for the same reason an unload is.

        A raise from a root-level inverse is **recorded for `idle()`**, not propagated:
        `effects.lifo` continues past a bad inverse and raises `RecoveryFailed` at the end
        (§2.9). The marker has no lifecycle and so no `outcome`; `idle()` is where background
        failures reach a caller.
        """
        for row in tuple(self._rows.values()):
            if _parent_fiber(row) is self._marker:
                row.retired = True
                self.divert(row, NoTarget)
        try:
            async with asyncio.timeout(grace):
                await self.settle()
        except TimeoutError:
            for row in tuple(self._rows.values()):
                if row.state is FiberState.LOADING and row.inertia is not None:
                    row.inertia.cancel()
            await self._settle_within(grace)
        # The root's own unload, counted as a transition: `settle()` waits for it and for what
        # it notifies, and its failure reaches `idle()`.
        self._marker.dispose.disarm()
        self.spawn_transition(unwind(self._marker.dispose.chain))
        try:
            await self._settle_within(grace)
        finally:
            # Algorithm 5 Line 27 for the one row that never unloads. The marker is not in
            # `_rows`, so no `unload` ever resets its accumulator — the chain the teardown just
            # consumed otherwise survived it, and with it the epoch that tells a closed episode
            # from a live one. The reset is what makes a leftover background task's push onto
            # the root refusable after `shutdown` (`DeadContext`, §1.3/OD-7) instead of
            # installing onto a chain nothing will ever run again. The unwind holds the tuple
            # it was handed, so a reset takes nothing away from it.
            self._marker.dispose.reset()

    async def _settle_within(self, seconds: float, /) -> None:
        """`settle()`, given up on after `seconds`. Only the waiting is cancelled."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self.settle()


def _conforms(runtime: Runtime, /) -> HostLike:
    """A static proof that `Runtime` satisfies `model.HostLike`.

    The protocol is not `@runtime_checkable`, so mypy's return-type check is the only thing
    that can state it. Nothing calls this; it fails the type check the moment `Runtime` drifts
    from the shape `Fiber`, `Context` and `Impl` annotate against — which is how the missing
    `insert` (declared on `HostLike`, called by `Context.use`, absent from this file's skeleton)
    was found.
    """
    host: HostLike = runtime
    return host
