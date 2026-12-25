"""`drive` — the unit-test seam (DESIGN.md §1.16).

A public path under the root gate. `drive` is not a paper term; the name is kept because it is
the right name for this seam on its own terms — the function *drives* one `ℑΓ` and performs
nothing else. **No migration argument is made for it**: R-F says no name from the present
package survives because of the present package, and that applies here too (OD-13).

`drive` builds its own tiny `FiberLike`/`ContextLike` pair rather than reaching for `fiber.py`
or `context.py` — this module's gate row (`["coeffects", "component", "effects", "engine",
"errors", "keys", "model"]`) has no edge to either, by design: the seam is for a component's
*apply* in isolation, with no registry, no reactivity and no other fiber in the world. (§5's
U12 row says "reusing `conftest`'s fakes", which a *source* module cannot do — it would import
the test suite — and `FakeContext` carries neither `set` nor `use`, which every provider in the
catalogue calls. The deviation is recorded in the unit's report.) `_Fiber` and `_Context` below
are that isolation — one fiber, one context, a local single-key-realm store built with
`coeffects.realm_of`/`plan_set`/`plan_unset` so `ctx.set` still enforces Definition 20's and
Definition 48's preconditions, and `engine.execute` driving the component's `apply` exactly as
the real runtime would, minus the task `arm` would spawn for it.

**What this seam does not simulate, by construction of "no registry, no tasks, no
lifecycle".** Each of these *raises*, loudly, rather than answering with something inert: a
seam that silently swallowed one of them would let a component pass here and fail against a
real `Runtime`, which is the one failure mode a test seam may not have.

- `ctx.host` — there is no registry to hand back.
- `ctx.effect` — Algorithm 1 Lines 9-18 are `engine.arm`, which spawns a task; a component
  that arms a background effect belongs to a suite driven against a real `Runtime` (U13). Note
  that `ctx.set` and `ctx.use`, which the real `Context` *implements* as `ctx.effect` calls,
  are simulated here directly and keep working.
- `ctx.derive_for` and `ctx.fiber.parent` — `drive` instantiates nothing, so there is no `π`
  and nothing derives a context from this one.

What `ctx.use` does simulate is the bookkeeping alone: it records the component it was asked
for in `Driven.used` and hands back a **detached** row (Algorithm 4 Lines 7-9 *not* run — no
uid from a host, no derived context, no bound `apply`, no `refresh`), so a component that keeps
the handle sees the shape the real `Context.use` returns and nothing of the child's own effects
runs.
"""

import asyncio
from collections.abc import Iterator
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, cast

from cordis.coeffects import effective_metadata, plan_set, plan_unset, realm_of
from cordis.component import Component, bind_config
from cordis.effects import Accumulator, Callback, Dispose, Effect, Inverse, lifo, read_callback
from cordis.engine import execute
from cordis.errors import AlreadyProvided, InactiveAccess, UndeclaredAccess, UndeclaredProvision
from cordis.keys import Key, NoTarget, Realm
from cordis.model import (
    ContextLike,
    FiberLike,
    FiberState,
    HostLike,
    Impl,
    Intercepts,
    Origin,
    Realms,
    Store,
    Target,
    View,
)

__all__ = ["Driven", "drive", "step_through"]


def _no_effect() -> None:
    """A placeholder `Callback` for a row whose `apply` was never bound (eq. 19's `idΓ`)."""
    return


class _Fiber:
    """A minimal `model.FiberLike` for one driven component — Definition 49's tuple, with no
    registry to live in.

    Plain mutable attributes, not a dataclass, for the same reason `conftest.FakeFiber` is one
    (`libs/cordis/CLAUDE.md`'s layout rule and §1.10b both name it): a dataclass field typed
    `Callable` reads as a method to mypy, so `FiberLike.apply` fails structurally against a
    generated `__init__`.
    """

    __slots__ = (
        "apply",
        "committed",
        "dispose",
        "enrolment",
        "inject",
        "inertia",
        "name",
        "origin",
        "outcome",
        "provide",
        "retired",
        "state",
        "target",
        "uid",
        "_ctx",
    )

    uid: int
    inject: frozendict[Key[Any, Any], Any]
    provide: frozenset[Key[Any, Any]]
    name: str
    apply: Callback
    state: FiberState
    outcome: BaseException | None
    origin: Origin
    retired: bool
    committed: View | None
    target: Target | NoTarget
    inertia: asyncio.Task[None] | None
    dispose: Accumulator
    enrolment: Dispose | None

    def __init__(
        self,
        component: Component[Any],
        /,
        *,
        uid: int = 1,
        state: FiberState = FiberState.ACTIVE,
        dispose: Accumulator | None = None,
    ) -> None:
        self.uid = uid
        self.inject = component.inject
        self.provide = component.provide
        self.name = component.name
        self.apply = _no_effect
        self.state = state
        self.outcome = None
        self.origin = "none"
        self.retired = False
        # `drive` instantiates nothing, so no `ctx.use` armed an entry for this row (§11).
        self.enrolment = None
        self.committed = frozendict()
        self.target = NoTarget
        self.inertia = None
        # **The same cell `execute` writes into** (§1.10a): `fiber.dispose` is provably the slot
        # the driven effect's inverses land in, so `ctx.fiber.dispose.chain` and
        # `Driven.inverses` are one value and a push through the fiber cannot be stranded.
        self.dispose = dispose if dispose is not None else Accumulator()
        self._ctx: ContextLike | None = None

    @property
    def ctx(self) -> ContextLike:
        """The derived realization — set once by `drive`, right after this fiber is built."""
        if self._ctx is None:
            raise AssertionError(
                f"{self.name!r} has no ctx: this is a detached row ctx.use handed back, which "
                f"drive never instantiated (§1.16 — no registry, no tasks, no lifecycle). A "
                f"component that drives its own child needs a real Runtime, not this seam."
            )
        return self._ctx

    @property
    def parent(self) -> ContextLike:
        """`π`. Drive instantiates nothing, so this fiber was instantiated on nothing real."""
        raise NotImplementedError(
            "drive derives no parent context: the fiber it builds is not instantiated on "
            "anything, so there is no π to hand back. A component that reads ctx.fiber.parent "
            "needs a real Runtime, not this seam."
        )


class _Context:
    """A minimal `model.ContextLike`, plus the two concrete `Context` methods a catalogue
    component actually calls: `set` and `use`.

    `set` goes through `coeffects.plan_set`/`plan_unset` against a one-fiber `Store`, so
    Definition 20's precondition (`AlreadyProvided`) and Definition 48's
    (`UndeclaredProvision`) still refuse exactly as the real `Context.set` would, and
    `__getitem__` applies the key's `view` the way OD-5 asks (`ι` is empty here, so the
    declared metadata `d(k)` off `inject` is the whole of the merge). `use` records the
    component it was asked to instantiate and runs none of Algorithm 4 (module docstring).

    Two tables, kept apart the way the real runtime keeps them: `_store` is `σ`, the
    provisions — what `ctx.set` installs, plus every dependency `drive` pre-bound, since in a
    real composition a dependency *is* in the one live store — and `fiber.committed` is `ω`,
    this fiber's own view, which is what Algorithm 6 reads. A pre-bound binding stands in for
    whatever fiber provides it in a real composition, and this seam has no such fiber, so the
    driven fiber is named as its provider; the realms cannot collide, because a key already in
    the store is one `plan_set` refuses.
    """

    __slots__ = ("_fiber", "_realms", "_sink", "_store", "_used", "_uids")

    def __init__(self, fiber: _Fiber, sink: Accumulator, used: list[Component[Any]], /) -> None:
        self._fiber = fiber
        self._sink = sink
        self._used = used
        self._store: Store = frozendict()
        self._realms: Realms = frozendict()
        self._uids = fiber.uid

    @property
    def fiber(self) -> FiberLike:
        return self._fiber

    @property
    def host(self) -> HostLike:
        raise RuntimeError(
            "drive performs no registry access: this component's effect reached ctx.host, "
            "which drive does not provide (§1.16 — no registry, no tasks, no lifecycle). Test "
            "it against a real Runtime instead."
        )

    def __getitem__[V](self, key: Key[V, Any], /) -> V:
        """Algorithm 6's two refusals, against this one fiber's `inject` and its own `ω`."""
        if key not in self._fiber.inject:
            raise UndeclaredAccess(key, self._fiber)
        committed = self._fiber.committed
        impl = None if committed is None else committed.get(key)
        if impl is None:
            raise InactiveAccess(key, self._fiber)
        return self._viewed(key, cast("Impl[V]", impl))

    def effect(self, callback: Callback, /, *, label: str | None = None) -> Dispose:
        """Algorithm 1 Lines 9-18 — **not simulated** (module docstring).

        It raises rather than recording the callback and handing back an inert dispose: an
        armed effect that silently never ran would install nothing, yield no inverse and leave
        the test green, which is the one failure mode a seam may not have. `ctx.set` and
        `ctx.use` do not come through here — this seam implements both directly.
        """
        named = f" ({label})" if label is not None else ""
        raise NotImplementedError(
            f"drive spawns no task, so it cannot arm the effect{named} that "
            f"{self._fiber.name!r} registered with ctx.effect: Algorithm 1 Lines 9-18 are "
            f"engine.arm, and §1.16's seam has no registry, no tasks and no lifecycle. Yield "
            f"the inverse from the component's own effect function, which drive does collect, "
            f"or drive the component against a real Runtime."
        )

    def tag(self, key: Key[Any, Any], /) -> object:
        """No delimiter is ever written in this seam."""
        return None

    def realms(self, keys: AbstractSet[Key[Any, Any]], /) -> Realms:
        """Every key at its own realm: this seam has no `ctx.isolate` to redirect one.

        Definition 24's diagonal, which is what `coeffects.realm_of` defaults to, so the
        answer is exact rather than a stand-in: `drive` is one fiber with no parent chain, so
        there is nothing a realm table could resolve *through*.
        """
        return frozendict({key: key.own_realm for key in keys})

    def derive_for(self, fiber: FiberLike, /) -> ContextLike:
        raise NotImplementedError("drive instantiates nothing, so no fiber derives a context from this one.")

    def set[V](self, key: Key[V, Any], value: V, /) -> Dispose:
        """`ctx.set` (Algorithm 2 Lines 4-12), against this fiber's own local `Store`.

        The precondition is decided by `coeffects.plan_set` and raised **synchronously**, as
        Definition 19 requires ("a violated precondition is signalled as an error producing no
        transition"). The `UndeclaredProvision` is re-raised naming this fiber, which `plan_set`
        cannot do — it receives the `provide` set and never the fiber (§1.4), so its own
        instance renders "fiber None" — and which is the same obligation the real `Context.set`
        carries.

        The inverse goes onto the one `Accumulator` `execute` writes into, so it is ordered
        against the component's own yields by R-A, and the returned `Dispose` applies that same
        inverse: `plan_unset`'s provider guard makes it a no-op the second time, so the handle
        and the chain cannot withdraw one binding twice.
        """
        decided = plan_set(self._store, self._realms, key, self._fiber.provide)
        if isinstance(decided, UndeclaredProvision):
            raise UndeclaredProvision(key, self._fiber)
        if isinstance(decided, AlreadyProvided):
            raise decided
        realm: Realm = decided
        self._store = self._store | {realm: Impl(key, value, self._fiber, self)}
        provider = self._fiber.uid

        def unset() -> None:
            self._store = plan_unset(self._store, realm, provider)

        self._sink.push(unset)

        async def dispose() -> None:
            unset()

        return dispose

    def use[C = None](self, component: Component[C], config: C | None = None, /) -> FiberLike:
        """`ctx.use` (Algorithm 4): record what was asked for; run none of Lines 7-9.

        The row handed back is detached — no uid from a host, no derived context, no bound
        `apply`, INACTIVE because nothing refreshed it — and no `refresh` and no O-Retire
        inverse exist for it. It is returned only so a component that keeps the handle sees the
        shape the real `Context.use` has (module docstring).

        **O-Insert's disjointness premise is not checked either**, and it sits *ahead* of Line
        7: the real `Context.use` raises `ProvisionConflict` eagerly from
        `decisions.plan_insert` over the `(key, realm)` pairs of the registry's claims, and
        this seam has no registry to draw a claim from. A parent whose child's provision
        collides with another row's therefore passes here and refuses against a real `Runtime`,
        which is where that premise belongs (U13).
        """
        self._used.append(component)
        self._uids += 1
        return _Fiber(component, uid=self._uids, state=FiberState.INACTIVE)

    def _bind(self, key: Key[Any, Any], value: Any, /) -> None:
        """Pre-bind one externally-supplied dependency: into `σ` and into this fiber's `ω`."""
        impl = Impl(key, value, self._fiber, self)
        self._store = self._store | {realm_of(self._realms, key): impl}
        committed = self._fiber.committed or frozendict()
        self._fiber.committed = committed | {key: impl}

    def _viewed[V](self, key: Key[V, Any], impl: Impl[V], /) -> V:
        """OD-5's access-time interception: `σ(k)(d(k) ⊕_k ι(k))` when the key declares a view.

        The view is the bound key's, as `Context`'s is, not the one the component read with. A
        key with no `view` is Algorithm 2 Line 3 verbatim, the stored value untouched. `ι` is
        empty in this seam (nothing here intercepts), so the merge is `d(k)` alone — read off
        `component.inject`, which is a *mapping* carrying Definition 26's declared metadata.
        The empty `ι` is built here rather than held as a module constant, because importing
        cordis builds nothing (`import-time-side-effects`, §3.3).
        """
        view = impl.key.view
        if view is None:
            return impl.value
        intercepts: Intercepts = frozendict()
        return view(impl.value, effective_metadata(intercepts, self._fiber.inject.get(key), impl.key))


@dataclass(frozen=True, slots=True)
class Driven:
    """What `drive` collected: the inverses, the bindings, the components `ctx.use` was asked
    for, and the raise if any."""

    inverses: tuple[Inverse, ...]
    """The chain `engine.execute` folded, **newest first** (R-A) — the same convention
    `effects.Accumulator.chain` carries, which is what makes `revert` exactly `effects.lifo`."""

    bound: frozendict[Key[Any, Any], Any]
    """The keys `drive`'s `**provided` resolved against the component's own `inject`, with the
    values they were given."""

    used: tuple[Component[Any], ...]
    """Every component `ctx.use` was called with, in call order. None of them were
    instantiated (module docstring)."""

    raised: BaseException | None
    """The exception an iteration raised, if any (§4.4 Failure) — never a `CancelledError`,
    which `engine.execute` re-raises instead of returning (OD-6), so it propagates out of
    `drive` itself rather than landing here."""

    async def revert(self) -> None:
        """Apply the collected inverses in LIFO order (Definition 18), which is how a unit
        test checks a component's own witness."""
        await lifo(self.inverses)


async def drive[C = None](component: Component[C], config: C | None = None, /, **provided: Any) -> Driven:
    """Drive one component's `apply` against a stub `Context` with the named keys pre-bound.

    It collects the inverses it yields and performs nothing else: `ℑΓ` run with no registry, no
    tasks, no lifecycle. Each name in `provided` is resolved against `component.inject` (by
    `Key.name`, §1.2's nominal linking) — never minted as a fresh `Key(name)`, which would hold
    a different `own_realm` and silently bind a key nothing reads (keys.py's module docstring).
    A name that resolves to nothing is refused, loudly, before anything runs.

    **A cancellation unwinds what the completed iterations installed, then propagates.** The
    chain's only channel out of here is the return value, which a propagating exception
    destroys, so without the unwind every inverse `execute` had already folded would be
    unrevertible for good — the one thing OD-6 forbids, and the same ruling `effects._compose`
    makes for the same reason. `execute` re-raises a `CancelledError` and returns every other
    raise (§2.1), so that is the one exception this path sees.
    """
    name_to_key: dict[str, Key[Any, Any]] = {key.name: key for key in component.inject}
    bound: dict[Key[Any, Any], Any] = {}
    for name, value in provided.items():
        key = name_to_key.get(name)
        if key is None:
            raise TypeError(
                f"drive() was given {name!r}, which {component.name!r} does not declare in its "
                f"`inject` ({sorted(name_to_key)!r} is what it declares). Pre-bind only the "
                f"keys the component reads; a name that resolves to nothing would silently "
                f"bind a key nothing asks for."
            )
        bound[key] = value

    sink = Accumulator()
    fiber = _Fiber(component, dispose=sink)
    used: list[Component[Any]] = []
    ctx = _Context(fiber, sink, used)
    fiber._ctx = ctx
    for key, value in bound.items():
        ctx._bind(key, value)

    # Algorithm 4 Line 9, through the one function that realizes it (§2.0): `config` is folded
    # into a fixed `e` once, here, and `fiber.apply` never re-reads it.
    callback = bind_config(component, cast("C", config))(ctx)
    fiber.apply = callback
    try:
        raised = await execute(callback, lambda: True, sink)
    except BaseException as exc:
        try:
            await lifo(sink.chain)
        except BaseException as unwound:
            raise exc from unwound
        raise

    return Driven(
        inverses=sink.chain,
        bound=frozendict(bound),
        used=tuple(used),
        raised=raised,
    )


def step_through(effect: Effect, /) -> Iterator[Inverse | None]:
    """One iteration at a time, for tests that need to interleave at a `Maybe(ℑ)` boundary —
    the granularity L-Divert's abort alternative falls at.

    **Synchronous, and so only the two synchronous shapes of `effects.read_callback`'s
    four-way dispatch.** `effect` is a value already in hand (what a `Callback` returned, not
    the `Callback` itself): a sync generator's `"iterator"` shape is handed back as it stands,
    so one `next()` runs exactly one step of the component's body and stops at the next
    `yield`; `"value"`/`None` (eq. 19's degenerate embedding) is a one-element iterator. The two
    shapes that need an `await` to advance — `"aiterator"` and `"coroutine"` — have no
    synchronous granularity to stop at, so this raises rather than silently blocking on
    `asyncio.run`: drive the whole effect with `drive` (or `engine.execute` directly) instead.

    **The refusal is raised by the call, not by the first `next()`** — this is deliberately not
    a generator function. A lazily-raising `step_through` hands back an iterator for an effect
    it cannot step, so a caller that never iterates is told nothing and an un-awaited coroutine
    is left behind it. §1's fixed signature is a *synchronous* function returning a synchronous
    iterator, so widening it to cover the two async shapes is not this unit's to do; the
    refusal above is the honest reading of it, and the unit's report says so.
    """
    shape, obj = read_callback(effect)
    if shape == "iterator":
        return cast("Iterator[Inverse | None]", obj)
    if shape == "value":
        return iter((cast("Inverse | None", obj),))
    raise TypeError(
        f'step_through only steps the synchronous shapes (a sync generator\'s "iterator" and '
        f'eq. 19\'s one-step "value"/None embedding); {shape!r} needs an `await` to advance '
        f"and has no synchronous granularity to stop at. Drive it with `drive` (or "
        f"`engine.execute`) instead."
    )
