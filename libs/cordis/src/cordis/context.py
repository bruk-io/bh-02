"""`Context` — Algorithms 2, 4 and 6 (DESIGN.md §1.10a).

`Context` constructs no `Fiber`: Algorithm 4's construction half is `HostLike.instantiate`,
which is what leaves this module with no edge to `fiber.py` (R-E).

**The internal slots.** `ctx[@@store]`, `ctx[@@isolate]`, `ctx[@@intercept]` and `ctx[δ_k]`
become private attributes: `_store` lives on the `Runtime` (one shared table, per the §1.4
sharing rule); `_realms`, `_intercepts` and `_tags` are per-`Context` **overlay** frozendicts
plus a `_parent_ctx` pointer, and every read of one walks the chain until a `Context` holds the
key or the root is reached. They are deliberately **not** reachable through `__getitem__` — the
`@@` notation is JS's answer to a string/symbol collision Python does not have (paper lines
2985-2987), and routing both through one subscript would let a coeffect key reach an opaque
slot. The one slot the shell outside this module needs, `ctx[δ_k]`, is the named method `tag`.

**An overlay holds only what its own operation set, and that is load-bearing** (§1.4, eq. 64).
`isolate` builds its child's overlay from `frozendict()` rather than from `self._realms`:
copying the parent's overlay down would freeze the parent's *other* entries into the child, so
a later `rewrite` on an ancestor — Algorithm 7 Line 6's fresh delimiter and Line 8's `ρ'`,
both written on a context that already has descendants — would stop being visible through
them, which is exactly what eq. 64 asserts and what `test_store_is_shared_tables_are_overlaid`
checks in all three directions.

**The pure tables take a `Realms`/`Intercepts` mapping; the resolution walks a chain.** The
bridge is a **one-entry resolved table built at each call boundary** (`_realms_for`,
`_intercepts_for`), never a flattened copy of the chain: `coeffects.realm_of`'s
`realms.get(key) or key.own_realm` then returns precisely what the walk resolved, and nothing
in `coeffects` or `decisions` needs widening.

**Three gaps in what this module was handed, all closed at the wave-4 integration.**

- CLOSED: `HostLike` had no registry-insertion member, so §2.4's preferred "the callback
  re-checks the premise and **only then** inserts" was unreachable: `host.instantiate`
  registered the row, and `use` must call it before `ctx.effect`, because `ctx.effect` is
  synchronous and `use` returns the fiber. `HostLike.insert` is now that member, and
  `instantiate` is Algorithm 4 Lines 7-9 and nothing more — Line 7 *builds* a `Fiber`, and
  putting it in `F_γ` is O-Insert's conclusion, which Definition 52 says the primitive takes,
  so registration never belonged to Lines 7-9 (§1.10c already described `instantiate` that
  way). `use`'s callback therefore re-checks, inserts, then refreshes, with **no self-filter**,
  and the consequence §1.10a cites against an eager insert is gone rather than accepted: a
  `ctx.use` whose callback never runs — a disarmed parent effect, a refused re-check — now
  registers nothing, where before it left an INACTIVE, un-retired, never-refreshed row that
  `Runtime.remove` could never drop (O-Remove's `τ_n = ⊤` can never come to hold for it) and
  whose provision claim stood against `plan_insert`/`relied`/`quiet` for ever.
- CLOSED: `Claim.realms` wants another row's resolved realm table, and `FiberLike.ctx` is a
  `ContextLike`, which had no realms accessor. `ContextLike.realms` is now that accessor
  (§1.2b, §1.10a), implemented here as the public half of `_realm_for`, so `_realms_of` asks
  the protocol instead of narrowing to `Context` — which had answered `frozendict()` for every
  foreign `ContextLike`, silently reading a double's isolation as "isolates nothing". It is on
  the protocol rather than private because `registry.notify` needs the same table for
  Algorithm 3 Line 5's realm test and `under-exposed-access` forbids it reaching `_realms`.
- CLOSED: `engine.execute` discarded the inverse of a `"value"`-shape callback when the guard
  was already false, and both `set`'s callback and `use`'s are that shape (§2.2 and §2.4 print
  them as "return an inverse"). Line 2 ran ahead of the guard, and for a plain function Line 2
  **is** the step, so the install ran and `while not done and guard()` then dropped the
  inverse it was holding: a `ctx.set` whose handle was disposed before its task's first step
  left the binding in the store with nothing able to withdraw it, and a `ctx.use` under an
  already-disarmed parent effect refreshed the child and lost its O-Retire — OD-6's one
  prohibition, in the case line 2225 claims is "closed, structurally" by Algorithm 1 Line 4.
  The fix is `engine`'s, where the defect was (the guard is read once ahead of Line 2); it was
  deliberately **not** worked around here by reshaping these two callbacks into generators,
  which would have hidden it from every other `ctx.effect` author. The three tests that were
  `xfail(strict=True)` on it now pass.

**One gap closed at the wave-5 integration: `_failed`'s write order.** `_failed` wrote
`fiber.origin = "iteration"` *before* calling `host.divert`, and `decide_refresh`'s `failed` is
exactly `origin == "iteration"` and collapses the `"unload"` branch to `"record"` (§1.7), so a
raise from an armed `ctx.effect` that landed **after** the fiber reached ACTIVE recorded a ⊥
target and spawned no deactivation at all: the fiber sat ACTIVE holding ⊥ for ever, permanently
¬`quiet` with no lifecycle rule applicable — Theorem 73(1) falsified at a reachable state, and
§4.4's printed Failure route ("through the same UNLOADING path as any deactivation") unreachable
for that case. The divert now precedes the `origin` write; see `_failed`. The fix is here and
not in `decisions`, because letting `failed` suppress the `"load"` branch alone would send an
already-INACTIVE failed fiber whose provider has gone into an UNLOADING that drains and reverts
nothing — an L-Leave out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` no rule permits, and a contradiction of §1.7's explicit
both-branch ruling.
"""

from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from typing import Any, cast

from cordis.coeffects import (
    derive_metadata,
    derive_realm,
    effective_metadata,
    installed_at,
    plan_set,
    plan_unset,
    read,
)
from cordis.component import Component, ConfigCell, bind_cell, bind_config
from cordis.decisions import Claim, Frame, binding_test, plan_insert, resolve_access
from cordis.effects import Accumulator, Callback, Dispose, Effect
from cordis.engine import arm, landing
from cordis.errors import (
    AlreadyProvided,
    CordisError,
    DeadContext,
    InactiveAccess,
    ProvisionConflict,
    UndeclaredAccess,
    UndeclaredProvision,
)
from cordis.keys import Key, NoTarget, Realm, Uid
from cordis.model import (
    ContextLike,
    FiberLike,
    FiberState,
    HostLike,
    Impl,
    Instantiation,
    Intercepts,
    Realms,
)

__all__ = ["Context"]

_DEAD = (FiberState.UNLOADING, FiberState.INACTIVE)
"""The two states OD-7 refuses a `ctx.effect` on: nothing would revert what it installed."""


def _refusal(fiber: FiberLike, /) -> DeadContext | None:
    """OD-7's state test as a pure decision: the error to raise, or `None` for a live fiber.

    The `decide` split, because two callers take it. `Context.effect` raises it before `arm`
    (nothing may be spawned when it fires), and `Context.use` raises it **before
    `host.instantiate`** — a refusal raised after the construction half would leave the child
    registered with its provision claim and no inverse to retire it, which is the one harm
    §1.10a cites against an eager insert.
    """
    if fiber.state in _DEAD:
        return DeadContext(fiber, fiber.state)
    return None


class _Seal:
    """The realms `Context.seal` draws: one of its own for every key but the exposed ones.

    `ρ` is total over `K`, and `K` is open, so the isolation of "every other key" cannot be a
    table written up front: each realm is drawn at its first use and kept, so that every read of
    one key under one seal answers the same atom.
    """

    __slots__ = ("_drawn", "exposed")

    def __init__(self, exposed: frozenset[Key[Any, Any]], /) -> None:
        self.exposed = exposed
        self._drawn: dict[Key[Any, Any], Realm] = {}

    def realm(self, key: Key[Any, Any], /) -> Realm:
        """This seal's realm for `key`."""
        return self._drawn.setdefault(key, Realm(f"{key.name} (sealed)"))


def _overlaid[T](
    start: Context, pick: Callable[[Context], Mapping[Key[Any, Any], T]], key: Key[Any, Any], /
) -> tuple[bool, T | None]:
    """Walk the parent chain for `key`, nearest overlay first (§1.4).

    Returns `(found, value)` rather than a sentinel so an overlay may legitimately hold `None`
    — a delimiter tag is an opaque `object` and nothing forbids that one. The walk is done
    afresh on every read, which is what makes an ancestor's *later* `rewrite` visible through a
    descendant derived before it (eq. 64, paper lines 3436-3437).
    """
    node: Context | None = start
    while node is not None:
        overlay = pick(node)
        if key in overlay:
            return True, overlay[key]
        node = node._parent_ctx
    return False, None


def _realms_of(fiber: FiberLike, keys: frozenset[Key[Any, Any]], /) -> Realms:
    """The realm each of `keys` resolves to on `fiber`'s own context, as a `Claim` wants it.

    It asks the row's context through `ContextLike.realms`, the protocol member promoted at
    the wave-4 integration precisely so this (and `registry.notify`) needs no narrowing to
    `Context`: narrowing answered `frozendict()` for every foreign `ContextLike`, which reads
    as "isolates nothing" and silently made a double's isolation invisible to `plan_insert`.

    A fiber whose context was never derived (Algorithm 4 Line 8 skipped) answers
    `frozendict()` rather than raising, because a half-built registry row is not this
    function's to validate — `use`'s eager check is a precondition, not a consistency audit.
    """
    try:
        return fiber.ctx.realms(keys)
    except AssertionError:
        # **`AssertionError` and nothing wider.** It is the one exception `Fiber.ctx` raises and
        # it means exactly "Algorithm 4 Line 8 never ran". A bare `except Exception` read any
        # failure of a foreign `ContextLike` as "isolates nothing", which silently made a
        # double's isolation invisible to `plan_insert`'s disjointness check — the one thing
        # promoting `realms` onto the protocol was meant to stop.
        return frozendict()


def _claimed_by(rows: Iterable[FiberLike], /) -> tuple[Claim, ...]:
    """Each row's provision at the realms its own context resolves."""
    return tuple(Claim(uid=row.uid, provide=row.provide, realms=_realms_of(row, row.provide)) for row in rows)


class Context:
    """`Γ∞` (Definition 28) — the first-class context (Table 2).

    Immutable to every public operation: deriving one (`isolate`/`intercept`/`use`) returns a
    new `Context` and writes nothing on the old; the mutable state lives in the `Runtime` and
    in the `Fiber`.

    The sharing rule (§1.4): the value store is reached through the host and is **shared by
    reference across the whole lineage**; `_realms`, `_intercepts` and `_tags` are per-`Context`
    **overlays** resolved through the parent chain, so a child overrides only what it set and an
    ancestor's later write is visible through every descendant (Algorithm 7's delimiter
    mechanism, eq. 64).

    The one writer is `rewrite`, reached only through `Runtime.rewrite_context`.
    """

    __slots__ = ("_fiber", "_host", "_intercepts", "_parent_ctx", "_realms", "_seal", "_tags")

    def __init__(
        self,
        *,
        host: HostLike,
        fiber: FiberLike,
        parent: Context | None = None,
        realms: Realms | None = None,
        intercepts: Intercepts | None = None,
        tags: frozendict[Key[Any, Any], object] | None = None,
        seal: _Seal | None = None,
    ) -> None:
        self._seal = seal
        self._host = host
        self._fiber = fiber
        self._parent_ctx = parent
        self._realms: Realms = realms if realms is not None else frozendict()
        self._intercepts: Intercepts = intercepts if intercepts is not None else frozendict()
        self._tags: frozendict[Key[Any, Any], object] = tags if tags is not None else frozendict()

    def __repr__(self) -> str:
        return f"Context(fiber=#{self._fiber.uid} ({self._fiber.name!r}))"

    # -- the read-only surface -------------------------------------------------------------

    @property
    def fiber(self) -> FiberLike:
        """`ctx.fiber` (Algorithm 6 Line 2)."""
        return self._fiber

    @property
    def host(self) -> HostLike:
        """The runtime, as a protocol."""
        return self._host

    @property
    def registry(self) -> Mapping[Uid, FiberLike]:
        """`ctx.registry = dom(F_γ)` (Table 2).

        Built from `host.rows()` on every read and handed out as an immutable mapping, so a
        caller cannot write the registry through it and cannot hold a stale view of it either.
        """
        return frozendict({row.uid: row for row in self._host.rows()})

    def tag(self, key: Key[Any, Any], /) -> object:
        """Algorithm 7's `δ_k`, deliberately not reachable through `__getitem__`.

        The resolved delimiter: this context's own overlay, else the nearest ancestor's, else
        `None` for a key no context in the lineage has tagged.
        """
        _, value = _overlaid(self, lambda ctx: ctx._tags, key)
        return value

    def derive_for(self, fiber: FiberLike, /) -> Context:
        """Algorithm 4 Line 8's `ctx[fiber ↦ fiber]`.

        Every table is left to the parent chain: the child's own overlays are empty, so it
        resolves exactly what this context resolves until it isolates or intercepts something
        of its own — and an ancestor's later `rewrite` reaches it (eq. 64).
        """
        return Context(host=self._host, fiber=fiber, parent=self)

    # -- the one mutator ------------------------------------------------------------------

    def rewrite(
        self,
        *,
        realms: Realms | None = None,
        intercepts: Intercepts | None = None,
        tags: frozendict[Key[Any, Any], object] | None = None,
    ) -> None:
        """**The one mutator on a `Context`, and the seam Algorithm 7 needs.**

        It replaces this context's own overlay in place. Three logical call sites, every one
        routed through `Runtime.rewrite_context`: Algorithm 7 Line 6 (the fresh delimiter tag
        per changed key), Algorithm 7 Line 8 (`entry.ctx[@@isolate] ← ρ'`), and §5.2.1's
        `metadata` change (paper line 3415). All three must be visible to contexts *already
        derived* from the entry's, which is what eq. 64 asserts and what the overlay-plus-parent
        chain delivers.

        It is **public, not `_private`**, because `registry.py` calls it and
        `under-exposed-access` forbids reaching into another module's `_names` (cordis's own
        tests included); keeping `Runtime.rewrite_context` its only caller is what makes
        "loader-only" a property of the import graph rather than of prose. It carries the same
        Lemma 59 exemption §2.7 states for Line 8.

        A table left out is left alone; an empty one passed explicitly clears that overlay.
        """
        if realms is not None:
            self._realms = realms
        if intercepts is not None:
            self._intercepts = intercepts
        if tags is not None:
            self._tags = tags

    # -- the one primitive ----------------------------------------------------------------

    def effect(self, callback: Callback, /, *, label: str | None = None) -> Dispose:
        """`effectΓ(e)` (Table 2) — the one primitive every other operation reduces to.

        Synchronous, and the callback runs inside the call up to its first suspension, so a
        plain function or generator has been applied by the time the handle is returned
        (`engine.arm` says why: Theorem 16). Delegates to `engine.arm` against **the
        accumulator on `self.fiber`** — the `Context` holds none of its own, so Algorithm 1
        Line 17's write and Algorithm 5 Line 26's `await fiber.dispose()` are provably the same
        slot and an inverse registered by a nested `ctx.effect` can never be stranded.

        A raise from an armed callback reports to the fiber **when it happens** (`_failed`:
        recorded as `outcome` with origin `"iteration"`, then `host.divert(fiber, NoTarget)`)
        rather than sitting in the completed task's value until teardown re-raises it
        mislabelled as a recovery failure.

        **It raises `DeadContext(self.fiber, self.fiber.state)` when the fiber is UNLOADING or
        INACTIVE, synchronously and before it calls `arm`** (OD-7), unless the caller is a step
        in flight (the last paragraph). A refusal raised later — at
        `arm`'s Line-17 push — would land *after* `spawn`, leaving the effect armed and running
        with its inverses in an `Accumulator` nobody can reach. That is unrevertible, the one
        thing OD-6 forbids, so nothing may be spawned when this check fires.

        **What the epoch does and does not give this method.** §1.3's epoch separates one
        episode from the next, and its one realization is `execute`'s `epoch=` keyword, which
        `reload` passes as `fiber.dispose.epoch`; `arm`'s Line-17 push carries no `epoch=` at
        all (verified in `engine.arm`, which says so at the line), so `Accumulator.push` cannot
        refuse here and §1.10a's "catch the `DeadContext` from `push` and re-raise it naming the
        fiber" has nothing to catch on this path. What `ctx.effect` refuses is therefore the
        *state*. A leftover background task of a closed episode calling `ctx.effect` while the
        fiber is LOADING or ACTIVE again is **not** refused; the only mechanism that would reach
        an arbitrary caller is a per-episode `ContextVar` bound by `reload` around `execute`,
        which is out of scope and is the owner's call (§1.3, §1.10a).

        **The one registration a leaving fiber takes** is from an armed effect's step that was
        in flight when it began to leave: `_sink` hands it to that effect, whose recovery
        reverts it.
        """
        return arm(
            self._sink(),
            callback,
            self._host.spawn,
            self._failed,
            label=label,
            eager=True,
            episode=self._fiber.dispose,
            leaving=lambda: self._fiber.state in _DEAD,
        )

    def _sink(self) -> Accumulator:
        """The accumulator a registration made now lands on.

        Raises:
            DeadContext: The fiber is UNLOADING or INACTIVE and no effect's step in flight
                would revert what was registered (OD-7).
        """
        fiber = self._fiber
        refusal = _refusal(fiber)
        if refusal is None:
            return fiber.dispose
        late = landing(fiber.dispose)
        if late is None:
            raise refusal
        return late

    def _failed(self, raised: BaseException, /) -> None:
        """`arm`'s `on_raise`: §4.4's Failure route, taken at the raise and not at disposal.

        The error is written as the fiber's `outcome` with origin `"iteration"` (R-G: a failed
        fiber is INACTIVE carrying an error, never a fifth state tag) and the fiber is diverted
        to ⊥, which is the ordinary route Algorithm 5 Lines 4-11 already know how to run.
        Without it a plugin whose `ctx.effect(start_server)` raised would read as healthy.

        **The three writes are ordered, and the order is load-bearing** (settled at the wave-5
        integration, where a raise landing *after* the fiber reached ACTIVE was found to leave it
        there for ever). `outcome` goes first, so the fiber already carries it when §4.4's
        amendment to `quiet` reads `has_outcome`. The **divert goes before `origin`**, because
        `decide_refresh`'s `failed` is `origin == "iteration"` (§1.7) and `failed=True` collapses
        the `"unload"` branch to `"record"` — so writing `origin` first left an ACTIVE fiber
        holding ⊥ with no deactivation ever spawned, permanently ¬`quiet` with no lifecycle rule
        applicable, which is Theorem 73(1) falsified at a reachable state. With the divert ahead
        of it, Algorithm 5 Lines 9-11 are reachable and the raise takes §4.4's printed route
        ("through the same UNLOADING path as any deactivation"). `origin` is still written
        **synchronously**, before any spawned transition can take its first step, so
        `decide_unload_exit` reads it at its own exit and answers `"inactive"` — the fiber
        settles INACTIVE carrying the error rather than chaining back into `reload`. The case
        where the raise lands while the fiber is still LOADING is unaffected: `decide_refresh`
        answers `"record"` on `in_flight` whatever `origin` holds.
        """
        fiber = self._fiber
        fiber.outcome = raised
        self._host.divert(fiber, NoTarget)
        fiber.origin = "iteration"

    # -- coeffects (Algorithm 2) ----------------------------------------------------------

    def get[V](self, key: Key[V, Any], /) -> V | None:
        """Algorithm 2 Lines 1-3. **Never raises** (paper line 3330).

        Returns `None` for an absent binding and performs **no check against `d`** — an author
        who uses `get` where enforcement matters silently loses Algorithm 6 (author
        obligation). Applies the key's `view` with `effective_metadata` when the key declares
        one (OD-5).
        """
        impl = read(self._host.store, self._realms_for(key), key)
        if impl is None:
            return None
        return self._viewed(key, impl)

    def set[V](self, key: Key[V, Any], value: V, /) -> Dispose:
        """Algorithm 2 Lines 4-12 — **one `ctx.effect` call**, not a bare mutation (line 3118).

        **The slot must not be another fiber's claim.** O-Insert keeps one claimant per
        `(k, r)`, but reads the realm of the row's own context; a `set` through a derived
        context could install at a pair some other row claims, and that row then failed with
        `AlreadyProvided` when it came to provide. It is `ProvisionConflict` here, to the
        caller that strayed. A row that also **declares** `k` holds no claim that counts: it
        loads only once another fiber has bound `(k, r)`, so it is never the one to install
        there.

        **Definition 20's preconditions are checked eagerly, synchronously, in `set` itself,
        before any effect is registered**: `coeffects.plan_set` either returns the resolved
        realm or returns `AlreadyProvided`/`UndeclaredProvision`, which `set` raises to its own
        caller. A check written inside the callback would run in the task `ctx.effect` spawned,
        so `set` has already returned and the exception reaches nobody — while Definition 20
        requires the violation be signalled as an error *producing no transition*, and a fiber
        whose provision silently failed would still reach ACTIVE with `dom(σ_n)` missing a key
        of `p_n`.

        **This method owes the `UndeclaredProvision` its fiber identity.** `plan_set` receives
        the attempting fiber's `provide` *set*, never the fiber (§1.4's signature), so it
        returns `UndeclaredProvision(key, None)` and the message would render as "fiber None
        provided 'cache', which it does not declare." Widening `plan_set` would put a shell
        shape into a pure module, so it is re-raised here naming `self.fiber` instead.
        `AlreadyProvided` needs nothing — its `provider` is recoverable from the store's
        `Impl.fiber`.

        The callback then performs the already-decided install and **re-checks** the slot. It
        runs inside this call on `Runtime`, so the binding is installed when `set` returns; a
        host that defers it opens a window, and a realm taken in it makes the callback raise,
        which is §4.4's Failure route proper. The callback and its inverse both close over the
        one resolved realm (OD-4), and the mutation always precedes its notification, so a
        dependent is never classified against a half-applied state.
        """
        fiber = self._fiber
        decided = plan_set(self._host.store, self._realms_for(key), key, fiber.provide)
        if isinstance(decided, UndeclaredProvision):
            raise UndeclaredProvision(key, fiber)
        if isinstance(decided, AlreadyProvided):
            raise decided
        realm: Realm = decided
        others = (row for row in self._host.rows() if row.uid != fiber.uid and key not in row.inject)
        taken = plan_insert(frozenset({key}), frozendict({key: realm}), _claimed_by(others))
        if taken is not None:
            raise self._with_fibers(taken, fiber)

        def callback() -> Effect:
            store = self._host.store
            held = store.get(realm)
            if held is not None:
                raise AlreadyProvided(key, realm, held.fiber)
            installed = Impl(key, value, fiber, self)
            self._host.commit(store | {realm: installed})
            self._host.notify(self, frozenset({key}))

            def undo() -> None:
                # **The slot this install occupies now, not the realm symbol alone** (§11).
                # `installed_at` answers the captured realm (OD-4(a)) unless Algorithm 7 Lines
                # 13-14 moved the install, in which case it answers where they moved it to —
                # without which a spliced binding was never withdrawn at all and Corollary 69
                # was false for the one provider shape the splice loop exists for.
                withdrawn = installed_at(self._host.store, installed)
                if withdrawn is None:
                    self._host.notify(self, frozenset({key}))
                    return
                self._host.commit(plan_unset(self._host.store, withdrawn, fiber.uid))
                # And the notification goes at the realm the binding was **reachable** at, which
                # is the same reading §10.1 already took for Algorithm 5 Lines 19 and 25: the
                # dependents that held a spliced binding resolve `s₂`, so a realm test built
                # from the issuing context — which for a pinned install still resolves `s₁` —
                # refreshed none of them, leaving a dependent ACTIVE against a retired, INACTIVE
                # provider whose inverses had already run, with the composition quiet.
                self._host.notify(self, frozenset({key}), binding_test({key: frozenset({withdrawn})}))

            return undo

        return self.effect(callback, label=f"set({key.name})")

    # -- derived contexts (Definitions 23, 25, 27) ----------------------------------------

    def isolate(self, key: Key[Any, Any], realm: Realm | None = None, /) -> Context:
        """`isolate(k, r)` (Definition 25) as a **derived realization** (Definition 23).

        A fresh `Context` with `realms = derive_realm(...)`; the parent is untouched, nothing is
        tracked, no inverse exists, and no `notify` fires — "discarding the child context
        suffices" (paper line 3170). `realm=None` draws a fresh `Realm()` (line 3171). No
        precondition: a key already isolated is reassigned rather than refused.

        The child's overlay is derived from `frozendict()`, not from this context's own table:
        an overlay holds only what its own operation set, which is what keeps a later `rewrite`
        on an ancestor visible through it (§1.4, eq. 64).
        """
        drawn = realm if realm is not None else Realm(key.name)
        return Context(
            host=self._host,
            fiber=self._fiber,
            parent=self,
            realms=derive_realm(frozendict(), key, drawn),
        )

    def seal(self, expose: Iterable[Key[Any, Any]] = (), /) -> Context:
        """`isolate` of every key but the exposed ones, as one derived context.

        An exposed key resolves as it does here. Every other key, whether or not anything has
        named it yet, resolves to a realm of this seal's own, so what is used on the returned
        context reads none of the outer bindings, by `ctx[k]` or `ctx.get(k)`, and provides
        beside them rather than against them. An `isolate` further down still wins for its key,
        and a seal within a seal exposes only what both name.

        It is Definition 25 applied to the complement of `expose`: derived, with no inverse and
        no notification. It is **not a sandbox** (paper §6.3): code that holds a context can
        still reach the runtime through `host`, and its parent through `fiber.parent`.
        """
        return Context(host=self._host, fiber=self._fiber, parent=self, seal=_Seal(frozenset(expose)))

    def intercept[M](self, key: Key[Any, M], metadata: M, /) -> Context:
        """`intercept(k, ν)` (Definition 27). Same derived shape; a **merge** with `ν` taking
        priority, never an overwrite. Never reloads anything (paper line 3415).

        The child's overlay holds `ν` alone. The merge with what is inherited is made at each
        read (`_intercepts_for`), so an ancestor's later change to `ι(k)` still reaches it.
        """
        return Context(
            host=self._host,
            fiber=self._fiber,
            parent=self,
            intercepts=frozendict({key: metadata}),
        )

    # -- instantiation (Algorithm 4) ------------------------------------------------------

    def use[C = None](
        self,
        component: Component[C],
        config: C | None = None,
        /,
        *,
        cell: ConfigCell[C] | None = None,
    ) -> FiberLike:
        """**Algorithm 4.**

        `use` itself is pure bookkeeping: `bind_config(component, config)` → an `Instantiation`
        → `host.instantiate(self, spec)` (which draws the uid, builds the `Fiber`, derives
        `fiber.ctx` and binds `fiber.apply`, and registers **nothing**) → an effect on this
        context whose callback starts a loop turn later → `return fiber`.

        **O-Insert's disjointness premise is checked eagerly in `use`**, at `(key, realm)`
        pairs, raising `ProvisionConflict` to the caller for the same reason `set`'s check is
        eager. The callback **tests `fiber.retired`, then re-checks the premise, then inserts
        the row** (`host.insert`) and calls `refresh(fiber)`; its inverse is the O-Retire
        closure, which writes `fiber.retired` and then diverts.

        **A fiber retired before its own O-Insert is never inserted, and the test goes ahead of
        the re-check** (§2.4; found at the wave-7 integration, by HMR's rollback). A `Fiber`
        object exists from `host.instantiate` onward while its row does not, so `fiber.retire()`
        is reachable in the window before this callback runs — `Loader._retract` takes exactly
        that route, retiring the replacement a `revise` has only *armed*. Nothing in the
        accumulator stops it: the retirement is of the **child**, not a disposal of this
        effect, so `arm`'s `armed` guard is still true and the callback still runs. Inserting
        then is not O-Insert's conclusion at all — `γ[n ↦ ⟨d, p, e, π, ∅, ⊥, 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾⟩]` writes
        `τ = ⊥` at a fresh name (paper line 2117, "O-Insert sets `τ = ⊥` at a name not already
        present") — and what it produced instead was Lemma 62(2)'s vestigial row, retired and
        INACTIVE, holding a provision claim that `Loader._retract` had already decided not to
        O-Remove (`_registered(fiber)` is false while the row is absent). The next O-Insert at
        those keys then raised `ProvisionConflict` against a dead fiber nothing could drop,
        which is HMR's "undoing the swaps already made" (paper line 3578) made unsound for any
        component that provides a key. So the retired fiber is **never applied** — the same
        answer §2.4 already gives a `use` whose parent effect was disarmed first — and the
        callback returns `None` rather than the O-Retire closure, there being no row to retire
        and `fiber.retired` already ⊤. The order matters on its own: a retired fiber whose
        `(key, realm)` the window has handed to someone else must skip in silence, where the
        re-check first would raise and send a fiber that is already out of service down §4.4's
        Failure route. `Context.set`'s callback needs no counterpart — it installs for
        `self._fiber`, whose own accumulator holds this effect's `dispose`, so the only route to
        a stale `set` is through the guard that already closes it.

        **Re-check *then* insert, which §2.4 names as the spelling to write, and it needs no
        self-filter.** `host.instantiate` is Algorithm 4 Lines 7-9 and registers nothing — Line
        7 builds a `Fiber`, and putting it in `F_γ` is O-Insert's conclusion, which Definition
        52 says the primitive *takes* — so at the re-check the registry does not hold this row
        and `self._claims()` is already free of it. `decisions.plan_insert` has no `m ≠ n`
        conjunct and cannot have one (a `Claim` is a projection of a registry row, and at the
        eager check the claimant has no row and no uid), which is exactly why the row must not
        be there yet rather than be filtered out afterwards. Registering in `instantiate` and
        filtering was this unit's first shipped form, and it left a `use` whose callback never
        runs — a disarmed parent effect, or a refused re-check — holding an **INACTIVE,
        un-retired, never-refreshed** row whose provision claim stands against
        `plan_insert`/`relied`/`quiet` and which `Runtime.remove` cannot drop, because
        O-Remove's `τ_n = ⊤` premise can never come to hold for it. Nothing reachable from this
        module could retire such a row, so the hole closed only by splitting the protocol
        member (wave-4 integration; `HostLike.insert`).

        **This method owes `ProvisionConflict` its two fibers**, the same convention `set` and
        `effect` carry: `plan_insert` returns `ProvisionConflict(key, realm, holder_uid, None)`,
        so it is re-raised with the holder resolved through `self.registry` when that uid is
        still registered, and with the fiber being inserted as the claimant at the re-check —
        at the eager check no claimant exists yet and `None` is the truthful answer.

        **OD-7's state refusal is taken here, before `host.instantiate`, and not left to
        `self.effect`.** It is the same refusal `effect` raises and names the same fiber, but
        `effect` is the *last* of §1.10a's four steps, so a `use` on an UNLOADING or INACTIVE
        fiber would draw a uid for a fiber nothing will ever instantiate. No row leaks now that
        registration is the callback's, but a drawn-and-abandoned uid is still a lie about
        `fresh_uid`'s one caller, and refusing before the construction half is free.
        §2.4's own two ordered steps keep their order; only the undocumented refusal moves.

        **`cell` is §5.2.1's `config`-delivery route** (§1.5, §1.13, added at the wave-6
        integration): the loader owns one `ConfigCell` per entry, and §1.13 says that cell is
        what "`Instantiation.apply_for` closes over" — which is literally `bind_cell`, and
        `bind_cell` had no caller at all while this was the only public way to instantiate and
        it folded a frozen payload in unconditionally. So a prepared cell is handed in here and
        `apply_for` becomes `bind_cell(component, cell)`, reading `cell.payload` at each
        episode. It carries §1.5's named Lemma 59(5) deviation, paid for at `apply_config`'s
        endpoint; `config` and `cell` are the two alternatives of one argument, so passing both
        is refused rather than silently preferring one.
        """
        if cell is not None and config is not None:
            raise CordisError(
                f"use({component.name!r}) was given both a `config` and a `cell`, which are the "
                "two alternatives of one argument: a frozen payload folded in at use time "
                "(`bind_config`) or the loader's one-slot cell read at each episode "
                "(`bind_cell`, §1.5's `config`-delivery route). Pass the payload through the "
                "cell alone - `ConfigCell(payload)` - when the component declares an `update` "
                "hook, and as `config` when it does not."
            )
        apply_for = bind_config(component, cast(C, config)) if cell is None else bind_cell(component, cell)
        spec = Instantiation(
            inject=component.inject,
            provide=component.provide,
            name=component.name,
            apply_for=apply_for,
        )
        eager = plan_insert(spec.provide, self._realms_for_all(spec.provide), self._claims())
        if eager is not None:
            raise self._with_fibers(eager, None)
        sink = self._sink()  # OD-7's refusal, ahead of the construction half
        fiber = self._host.instantiate(self, spec)

        def callback() -> Effect:
            again = (
                None
                if fiber.retired
                else plan_insert(fiber.provide, self._realms_for_all(fiber.provide), self._claims())
            )
            if fiber.retired or again is not None:
                # No O-Insert is taken, so there is no O-Retire to keep: `Runtime.remove` never
                # sees a fiber that is not a row, and the entry would hold it for ever.
                enrolment, fiber.enrolment = fiber.enrolment, None
                if enrolment is not None:
                    sink.discard(enrolment)
            if fiber.retired:
                # Retired between the arming and this callback, so there is no O-Insert to
                # take: see the method docstring's "a fiber retired before its own O-Insert".
                # Ahead of the re-check, because a key its own withdrawn claim has freed for
                # someone else must make this a silent skip rather than §4.4's Failure route.
                return None
            if again is not None:
                refused = self._with_fibers(again, fiber)
                # §11: the premise refused **this** fiber, so the raise is recorded on it as
                # well as reaching the arming fiber through `_failed`. Without this write a
                # `(key, realm)` collision between two entries of one `Loader.apply` round —
                # where both eager checks see a registry the winner's armed callback has not
                # inserted into yet — left the loser INACTIVE with `outcome=None` and the only
                # copy of the error on the arming fiber, which for a top-level entry is the root
                # marker whose `divert(⊥)` is a no-op at ⊥ and which `Inspection` cannot
                # project. `loader.fiber_of(id).outcome` now carries it. `origin` is
                # `"iteration"` for the same reason `_failed` writes it: the fiber failed in its
                # own right, so `decide_refresh` must answer `"record"` for it ever after rather
                # than letting a later `notify` activate a fiber that holds no row.
                if fiber.outcome is None:
                    fiber.outcome = refused
                    fiber.origin = "iteration"
                raise refused
            self._host.insert(fiber)  # O-Insert's conclusion, after its premise
            self._host.refresh(fiber)

            def retire() -> None:
                fiber.retired = True
                self._host.divert(fiber, NoTarget)

            return retire

        # The handle is kept on the child as `enrolment` (§11): it *is* the entry this call
        # pushes onto **this** fiber's accumulator, and `Runtime.remove` is what drops it.
        # Nothing here disposes it - the entry is the child's O-Retire (Definition 52) and must
        # stand for as long as the row does - and the write is before the callback's task can
        # run, so a row the registry holds always carries the entry that retires it.
        # Not through `self.effect`, which starts its callback inside the call: O-Insert waits
        # one loop turn. Its inverse is O-Retire, which writes only the child's own `τ` and so
        # commutes with every other inverse on this accumulator, and Theorem 43 covers the
        # order Theorem 16 would otherwise have to. OD-7's refusal was taken above.
        fiber.enrolment = arm(
            sink,
            callback,
            self._host.spawn,
            self._failed,
            label=f"use({component.name})",
            episode=self._fiber.dispose,
        )
        return fiber

    # -- declared access (Algorithm 6) ----------------------------------------------------

    def __getitem__[V](self, key: Key[V, Any], /) -> V:
        """**Algorithm 6.**

        Materializes the frame chain by walking `fiber.parent.fiber` and hands it to
        `decisions.resolve_access`, then reads `.value` off the returned `Impl` (applying its
        key's `view` with `effective_metadata` if it declares one — OD-5). The Python-native
        replacement for the TS `Proxy` `get` trap (paper line 3312).

        **It owes Algorithm 6's two refusals their fiber.** `decisions.Frame` carries a `uid`,
        not a fiber — §1.7 fixes its fields and the walk is pure — so the message would render
        "fiber 3" where §1.1's contract is "#3 ('postgres')". Both are caught and re-raised.
        Line 5 names the frame that *declares* the key, which may be an ancestor of the accessing
        fiber: `self.registry[uid]` when that uid is still registered, the bare uid otherwise.
        Line 6 names the accessing fiber, whose `inject` is the one missing the key.
        """
        frames = self._frames(key)
        try:
            impl = resolve_access(frames, key)
        except InactiveAccess as exc:
            raise InactiveAccess(key, self._row(exc.fiber)) from None
        except UndeclaredAccess:
            raise UndeclaredAccess(key, self._fiber) from None
        return self._viewed(key, impl)

    def __contains__(self, key: object, /) -> bool:
        """Whether `ctx[key]` would answer with a value rather than raise.

        §1.10a fixes the signature and states no contract, so the ruling is Python's own: `in`
        agrees with `[]`. It is Algorithm 6's walk and nothing else — `False` for a key no
        frame from this fiber to the root declares (Line 6), `False` for one declared with
        nothing committed (Line 5), `True` at Line 4's first committed frame, **the accessing
        fiber's own or an ancestor's**. A second conjunct on `self.fiber.inject` was the
        alternative and is rejected: it would answer `False` for a key an ancestor commits and
        `ctx[key]` returns, so `if key in ctx: ctx[key]` — the one idiom this method exists
        for — would skip a readable binding. "Does *this* fiber declare it" is a question about
        `fiber.inject`, which is public and answers it directly.

        A non-`Key` is `False` rather than a `TypeError`, because `in` is a membership test
        and `key` is typed `object` (the `__contains__` protocol admits anything).
        """
        if not isinstance(key, Key):
            return False
        try:
            resolve_access(self._frames(key), key)
        except InactiveAccess, UndeclaredAccess:
            return False
        return True

    def realms(self, keys: AbstractSet[Key[Any, Any]], /) -> Realms:
        """`ρ` resolved through the parent chain, restricted to `keys` (`ContextLike.realms`).

        The public half of `_realm_for`, promoted onto the protocol at the wave-4 integration
        because `registry.notify` and `Claim.realms` both need *a context's* resolved table
        and reach it only as a `ContextLike` (§1.2b). Every key in `keys` gets an entry, so
        the result is exact rather than an overlay: a key the chain isolates nowhere maps to
        `key.own_realm`, Definition 24's diagonal, which is what `coeffects.realm_of` would
        have defaulted to.
        """
        return frozendict({key: self._realm_for(key) for key in keys})

    # -- the internal slots ---------------------------------------------------------------

    def _realm_for(self, key: Key[Any, Any], /) -> Realm:
        """`ρ(k)` resolved through the parent chain, with Definition 24's diagonal default."""
        node: Context | None = self
        while node is not None:
            if key in node._realms:
                return node._realms[key]
            if node._seal is not None and key not in node._seal.exposed:
                return node._seal.realm(key)
            node = node._parent_ctx
        return key.own_realm

    def _realms_for(self, key: Key[Any, Any], /) -> Realms:
        """The one-entry `Realms` the pure functions read `key` through (see the docstring)."""
        return frozendict({key: self._realm_for(key)})

    def _realms_for_all(self, keys: frozenset[Key[Any, Any]], /) -> Realms:
        """`_realms_for` over a key set, for `plan_insert`'s `(key, realm)` pairs."""
        return self.realms(keys)

    def _intercepts_for(self, key: Key[Any, Any], /) -> Intercepts:
        """The one-entry `Intercepts` `effective_metadata` reads `ι(k)` through.

        Each context holds only its own `ν`; `ι(k)` is their `⊕_k` folded from the root down
        (Definition 27), a nearer one taking priority. Folded at every read, so no context holds
        a copy of an ancestor's metadata.
        """
        held: list[Any] = []
        node: Context | None = self
        while node is not None:
            if key in node._intercepts:
                held.append(node._intercepts[key])
            node = node._parent_ctx
        folded: Intercepts = frozendict()
        for metadata in reversed(held):
            folded = derive_metadata(folded, key, metadata)
        return folded

    def _viewed[V](self, key: Key[V, Any], impl: Impl[V], /) -> V:
        """OD-5's access-time interception: `σ(k)(d(k) ⊕_k ι(k))` when the key declares a view.

        `σ(k)` and `⊕_k` come from the key the binding was **installed** under, not the `Key`
        the reader passed: equality is by name, so a reader's own `Key` of that name would
        otherwise choose its access function, or none. Where the two names differ (two keys
        isolated to one realm) the view is still the provider's, and `d`, `ι` and `⊕` are those
        of the key the reader asked for.

        A key with no `view` is Algorithm 2 Line 3 verbatim — the stored value, untouched —
        which is the whole of OD-5's "(a) is Algorithm 2 verbatim when interception is unused".
        """
        view = impl.key.view
        if view is None:
            return impl.value
        asked: Key[Any, Any] = impl.key if impl.key == key else key
        declared = self._fiber.inject.get(asked)
        return view(impl.value, effective_metadata(self._intercepts_for(asked), declared, asked))

    def _frames(self, key: Key[Any, Any], /) -> tuple[Frame, ...]:
        """Algorithm 6 Line 2's chain, materialized from `ctx.fiber` upward.

        The climb is `fiber.parent.fiber` and it terminates at Line 6's **root marker**, which
        `FiberLike` and `ContextLike` give no predicate for (recorded in the unit's report), so
        it is read off the chain itself in the two shapes a root can have: `π` absent, which is
        §1.10b's `Fiber` with `parent=None` and what `Runtime.root` builds, and `π` the fiber's
        own context, which is the only root a `FiberLike` whose `parent` may not be `None` can
        express — `conftest`'s `fiber` fixture among them. A row whose `parent` is unreachable
        altogether (Algorithm 4 Line 8 never ran) is treated as the end too, so it answers
        `UndeclaredAccess` rather than raising something Algorithm 6 has no route for. The
        seen-identity guard means a malformed, cyclic chain terminates instead of spinning.
        """
        frames: list[Frame] = []
        seen: set[int] = set()
        fiber = self._fiber
        realm = self._realm_for(key)
        while id(fiber) not in seen:
            seen.add(id(fiber))
            above = _parent_fiber(fiber)
            root = above is None or above is fiber
            # An ancestor answers for `key` only at the realm this context resolves it to: the
            # one it resolves `key` to now, or the one its committed binding sits at, which is
            # still `key` here after a revision has moved the ancestor alone. The accessor's
            # own frame is not asked: its view is what it was loaded with, and it reads it
            # through its teardown even after a revision moves its realm (Theorem 70).
            committed = fiber.committed
            same = (
                fiber is self._fiber
                or _realms_of(fiber, frozenset({key})).get(key, key.own_realm) is realm
                or (
                    committed is not None
                    and key in committed
                    and installed_at(self._host.store, committed[key]) is realm
                )
            )
            frames.append(
                Frame(
                    uid=fiber.uid,
                    committed=committed,
                    inject=fiber.inject,
                    is_root=root,
                    same_realm=same,
                )
            )
            if root or above is None:
                break
            fiber = above
        return tuple(frames)

    def _row(self, uid: object, /) -> object:
        """A uid resolved to its registered fiber, for a message; the bare uid otherwise."""
        rows = self.registry
        if isinstance(uid, int) and uid in rows:
            return rows[uid]
        return uid

    def _with_fibers(self, conflict: ProvisionConflict, claimant: FiberLike | None, /) -> ProvisionConflict:
        """`plan_insert`'s conflict, re-raised with both fibers §1.1's message contract wants."""
        return ProvisionConflict(conflict.key, conflict.realm, self._row(conflict.holder), claimant)

    def _claims(self) -> tuple[Claim, ...]:
        """O-Insert's `∀m ∈ dom(F_γ)`, projected one `Claim` per row (paper line 1747).

        **No `exclude` parameter.** It had one while `host.instantiate` registered the row, to
        drop the inserting fiber's own `Claim` at the callback's re-check and so make
        `plan_insert`'s missing `m ≠ n` conjunct harmless (§2.4's second spelling). Since
        registration moved into the callback (`HostLike.insert`), the row is not in
        `host.rows()` at either check, so the filter was vestigial — and keeping it would be a
        standing self-exemption against a registry that no longer holds the row, which is the
        one thing that could hide a genuine self-conflict if the order ever moved back.
        """
        return _claimed_by(self._host.rows())


def _parent_fiber(fiber: FiberLike, /) -> FiberLike | None:
    """`π` as a fiber, or `None` when this row has no parent context to climb to.

    **The root marker's `π` is `None`** and that is the first branch, not an exception: §1.10b
    builds the root as "the fiber with no `π`" (a root `Fiber` whose parent were its own
    context cannot be built in any order), and `FiberLike.parent` types the property as
    `ContextLike` while the marker answers `None` through it. Reading the marker by catching
    the `AttributeError` that `None.fiber` raises would make the one designed root shape
    indistinguishable from a genuine fault inside somebody's `parent`.

    The `except` is what remains for a row whose Algorithm 4 Line 8 never ran, which raises
    from `parent` (`conftest.FakeFiber` does, deliberately). The walk treats it as the chain's
    end too, because the alternative is an exception out of `ctx[key]` that Algorithm 6 has no
    route for; `resolve_access` then answers `UndeclaredAccess` for a chain with no root.
    """
    try:
        parent: ContextLike | None = fiber.parent
    except Exception:  # noqa: BLE001 - a half-built row ends the chain; see the docstring
        return None
    return None if parent is None else parent.fiber


def _conforms(ctx: Context, /) -> ContextLike:
    """A static proof that `Context` satisfies `model.ContextLike`.

    The protocol is not `@runtime_checkable`, so mypy's return-type check is the only thing
    that can state it. Nothing calls this; it fails the type check the moment `Context` drifts
    from the shape the `Fiber`, the `Impl` and the runtime annotate against.
    """
    return ctx
