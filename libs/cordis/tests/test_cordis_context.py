"""Algorithms 2/4/6's shell: `effect`, `get` (never raising), `set` (its preconditions eager and
synchronous), `isolate`, `intercept`, `use` (the registry insertion inside the callback) and
`ctx[key]`, plus the §1.4 sharing rule asserted through public behaviour only - a `set` on a
derived context visible through the parent, deriving leaving the parent's resolution
unchanged, and an ancestor's **later** write visible from an already-derived child.

Integration tests of one shell module: the real `Context` is driven against `conftest`'s
`FakeHost`/`FakeFiber` doubles for the two `model` protocols it talks to, which is what R-E's
protocol split exists for - `registry.py` is three waves away. Nothing here asserts on a
double's own behaviour: every assertion is about what the real `Context` returned, raised,
installed in the host's store, or asked the host to do.

Two local probes, each a `FakeHost` subclass, read a *moment* the base double does not record:
`StoreProbe` captures the store as it stood at each `notify`, which is how "the mutation always
precedes its notification" (§2.2) is observable at all, and `RetireProbe` captures
`fiber.retired` as it stood at each `divert`, which is how "the inverse writes `retired` and
**then** diverts" (§2.4, Definition 52) is observable.

The toy keys come from `conftest` and are never re-minted: `Key` equality is by `name` while
`own_realm` is drawn per *object* (§1.2), so a local `Key("db")` would compare equal to
`conftest.DB` and still resolve to a second store slot. `SETTINGS` below is a **new** name, not
one of the toy keys, because OD-5's access-time interception needs a key that declares a
`Monoid` and a `view` and no toy key does.

Every asynchronous test bounds its own wait: `drain` runs what `FakeHost.spawn` created under an
`asyncio.timeout`, because `ctx.effect` returns before the callback's first step (Algorithm 1
Line 18) and nothing is installed until that task has run.
"""

import asyncio
from collections.abc import Callable, Coroutine, Iterable, Mapping
from collections.abc import Set as AbstractSet
from typing import Any

import pytest
from libs.cordis.tests.conftest import CACHE, DB, LOG, FakeFiber, FakeHost

from cordis import (
    AlreadyProvided,
    Component,
    ConfigCell,
    CordisError,
    DeadContext,
    Effect,
    FiberState,
    InactiveAccess,
    Key,
    NoTarget,
    NotifyTest,
    ProvisionConflict,
    Realm,
    Store,
    UndeclaredAccess,
    UndeclaredProvision,
    Update,
    component,
)
from cordis.context import Context
from cordis.model import ContextLike, FiberLike

# --- a key that exercises OD-5's access-time interception ------------------------------------


class DictMerge:
    """A right-biased dict `Monoid` (Definition 26), so `ι(k) ⊕_k ν` is observable.

    `merge`'s right operand wins on a shared name, which is Definition 27's priority (paper
    lines 3175-3176) and what `intercept` has to preserve.
    """

    empty: frozendict[str, str] = frozendict()

    def merge(self, left: frozendict[str, str], right: frozendict[str, str], /) -> frozendict[str, str]:
        """`⊕_k`: a union with `right` taking priority."""
        return left | right


SETTINGS: Key[str, frozendict[str, str]] = Key(
    "settings",
    metadata=DictMerge(),
    view=lambda value, metadata: f"{value}{metadata.get('suffix', '')}",
)
"""A key whose `view` renders `d(k) ⊕_k ι(k)` into the value, so OD-5's "(a) is Algorithm 2
verbatim when interception is unused and Definition 27 when it is" is testable through `get`."""


# --- the toy components `use` is driven with -------------------------------------------------


def toy[C](
    apply: Callable[[Any, C], Effect],
    /,
    *,
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
    update: Update[C] | None = None,
) -> Component[C]:
    """`component`, called with the effect function first.

    §1.6 fixes `component` as a two-call decorator, and mypy solves a generic function's type
    variables at the *outer* call: `@component(provide=(DB,))` fixes `C` before it ever sees
    the decorated function, so every component here would be a `Component[Never]` and `use`'s
    `config` would stop being checked. Taking the effect function as an argument puts `C` in
    this call's parameters, and forwarding `update` puts it in `component`'s own, which is what
    makes the inner application check. `cordis_catalogue` carries the same helper for the same
    reason.
    """
    return component(inject=inject, provide=provide, name=name, update=update)(apply)


def _provide_db(ctx: Any, config: str) -> Effect:
    """Provides `db` from its configuration, so `use`'s `bind_config` is observable."""
    ctx.set(DB, config)
    return None


db_provider: Component[str] = toy(_provide_db, provide=[DB], name="db_provider")
"""A component with a non-empty `provide`: O-Insert's premise has content for it."""


def _do_nothing(ctx: Any, config: None) -> Effect:
    """Declares and provides nothing: O-Insert's premise is vacuous for it."""
    return None


bystander: Component[None] = toy(_do_nothing, name="bystander")
"""A component that can never conflict, however full the registry is."""


# --- the harness -----------------------------------------------------------------------------


def root_ctx(host: FakeHost, fiber: FakeFiber, /) -> Context:
    """A real `Context` over the two doubles, with `fiber` as Algorithm 6's root marker.

    The root marker is the fiber whose parent context is its own, which is the shape
    `Context._frames` terminates the climb at and the shape `conftest`'s own `fiber` fixture
    already builds.
    """
    ctx = Context(host=host, fiber=fiber)
    fiber.own_ctx = ctx
    fiber.own_parent = ctx
    return ctx


def child_of(parent: Context, host: FakeHost, /, **kwargs: Any) -> FakeFiber:
    """A registered child row whose context is derived from `parent` (Algorithm 4 Line 8)."""
    row = FakeFiber(uid=host.fresh_uid(), **kwargs)
    row.own_parent = parent
    row.own_ctx = parent.derive_for(row)
    host.registry[row.uid] = row
    return row


async def drain(host: FakeHost, /) -> None:
    """Run every task the host was asked to spawn, including ones spawned while draining."""
    async with asyncio.timeout(2):
        while host.tasks:
            pending = tuple(host.tasks)
            host.tasks.clear()
            await asyncio.gather(*pending)


class RootMarker(FakeFiber):
    """§1.10b's root marker: the row whose `π` is `None`, which `FakeFiber` cannot express.

    `FiberLike.parent` is typed `ContextLike` and `FakeFiber.parent` raises when it was never
    derived, so the one shape `Runtime.root` will actually build — a `Fiber` constructed with
    `parent=None` — has no `conftest` double. This is it, and it is what keeps Algorithm 6's
    Line 6 honest for the real root rather than only for the self-parented stand-in.
    """

    @property
    def parent(self) -> Any:
        """`π` absent: the marker Algorithm 6 Line 6 terminates at."""
        return None


class StoreProbe(FakeHost):
    """A `FakeHost` that records the store as it stood at the moment of each `notify`."""

    def __init__(self) -> None:
        super().__init__()
        self.at_notify: list[Store] = []

    def notify(
        self,
        ctx: ContextLike,
        keys: AbstractSet[Key[Any, Any]],
        test: NotifyTest | None = None,
        /,
    ) -> frozenset[FiberLike]:
        """Capture the store, then record the notification as the base double does."""
        self.at_notify.append(self.store)
        return super().notify(ctx, keys, test)


class RetireProbe(FakeHost):
    """A `FakeHost` that records `fiber.retired` as it stood at the moment of each `divert`."""

    def __init__(self) -> None:
        super().__init__()
        self.at_divert: list[tuple[int, bool]] = []

    def divert(self, fiber: FiberLike, target: Any, /) -> None:
        """Capture the retirement flag, then divert as the base double does."""
        self.at_divert.append((fiber.uid, fiber.retired))
        super().divert(fiber, target)


@pytest.fixture
def live(host: FakeHost, fiber: FakeFiber) -> Context:
    """A root context whose fiber is mid-episode, so `ctx.effect` is not refused (OD-7)."""
    fiber.state = FiberState.LOADING
    return root_ctx(host, fiber)


# --- Algorithm 2: get -------------------------------------------------------------------------


def test_get_never_fails(host: FakeHost, fiber: FakeFiber) -> None:
    """Paper line 3330: `ctx.get` never raises where `ctx[key]` does."""
    fiber.inject = frozendict({DB: None})
    ctx = root_ctx(host, fiber)

    assert ctx.get(DB) is None  # declared, nothing bound
    assert ctx.get(CACHE) is None  # not declared either: still no raise, no check against `d`

    with pytest.raises(InactiveAccess):
        ctx[DB]
    with pytest.raises(UndeclaredAccess):
        ctx[CACHE]

    host.bind(DB, "bound", fiber)
    assert ctx.get(DB) == "bound"

    # and **no check against `d`**: an undeclared key reads straight out of the store, which is
    # what makes `get` the enforcement-free half of line 3330's contrast with `ctx[key]`.
    host.bind(CACHE, "undeclared", fiber)
    assert ctx.get(CACHE) == "undeclared"
    with pytest.raises(UndeclaredAccess):
        ctx[CACHE]


def test_get_applies_the_keys_view_with_the_effective_metadata(host: FakeHost, fiber: FakeFiber) -> None:
    """OD-5: `σ(k)(d(k) ⊕_k ι(k))`, with no interception the stored value untouched."""
    plain = root_ctx(host, fiber)
    host.bind(SETTINGS, "value", fiber)
    assert plain.get(SETTINGS) == "value"  # ε_k: Algorithm 2 Line 3 verbatim

    fiber.inject = frozendict({SETTINGS: frozendict({"suffix": "-declared"})})
    assert plain.get(SETTINGS) == "value-declared"  # d(k) alone


# --- Algorithm 2: set -------------------------------------------------------------------------


async def test_precondition_raises_to_the_caller(host: FakeHost, fiber: FakeFiber) -> None:
    """Definitions 19/20, §2.2: the refusal reaches the caller, synchronously, no task spawned."""
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING

    ctx.set(DB, "one")
    await drain(host)
    assert host.store[DB.own_realm].value == "one"

    settled = tuple(host.calls)
    with pytest.raises(AlreadyProvided) as caught:
        ctx.set(DB, "two")

    assert caught.value.key is DB
    assert caught.value.realm is DB.own_realm
    assert caught.value.provider is fiber  # recoverable from the store's own Impl
    assert tuple(host.calls) == settled  # nothing spawned, nothing notified
    assert not host.tasks
    assert host.store[DB.own_realm].value == "one"  # and nothing mutated


def test_set_within_provision(host: FakeHost, fiber: FakeFiber) -> None:
    """Definition 48 / paper line 1663: a key outside `p` raises, naming this fiber (§1.10a)."""
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING

    with pytest.raises(UndeclaredProvision) as caught:
        ctx.set(CACHE, "x")

    assert caught.value.key is CACHE
    assert caught.value.fiber is fiber  # `plan_set` returns None here; `set` owes it the fiber
    assert f"#{fiber.uid}" in str(caught.value)
    assert f"{fiber.name!r}" in str(caught.value)
    assert host.store == frozendict()
    assert not host.calls


async def test_set_notifies_after_the_mutation_in_both_directions() -> None:
    """§2.2: install then notify, delete then notify - never a half-applied state."""
    host = StoreProbe()
    fiber = FakeFiber(uid=host.fresh_uid(), provide=frozenset({DB}), state=FiberState.LOADING)
    host.registry[fiber.uid] = fiber
    ctx = root_ctx(host, fiber)

    handle = ctx.set(DB, "value")
    await drain(host)
    assert len(host.at_notify) == 1
    assert host.at_notify[0][DB.own_realm].value == "value"  # installed before the notify

    await handle()
    await drain(host)
    assert len(host.at_notify) == 2
    assert DB.own_realm not in host.at_notify[1]  # withdrawn before the notify
    assert host.store == frozendict()


async def test_set_inverse_unsets_the_realm_captured_at_install(host: FakeHost, fiber: FakeFiber) -> None:
    """OD-4: the inverse closes over the realm resolved at install, not the one resolved later."""
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING

    handle = ctx.set(DB, "value")
    await drain(host)
    assert host.store[DB.own_realm].value == "value"

    ctx.rewrite(realms=frozendict({DB: Realm("moved")}))  # ρ turns on the same lineage
    await handle()
    await drain(host)

    assert host.store == frozendict()  # (a): the captured realm. (b) would strand the binding.


class DeferringHost(FakeHost):
    """A host that starts no task inside `spawn`, whatever it is asked: the one way a window
    opens between `set`'s eager check and its callback."""

    def spawn[T](
        self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False, eager: bool = False
    ) -> asyncio.Task[T]:
        return super().spawn(coro, undoing=undoing)


async def test_set_recheck_fails_when_the_realm_is_taken_in_the_window(fiber: FakeFiber) -> None:
    """§2.2's second half: the callback **re-checks**, and a lost race is §4.4's Failure route.

    The eager check passed, so `set` returned a handle; the realm is then taken before the
    spawned task runs its first step. The re-check has to see that, and the *providing* fiber
    is the one that fails — with the error as its `outcome`, origin `"iteration"` and a divert
    to ⊥ — rather than the install overwriting another provider's binding. `Runtime` starts an
    effect inside the call, so only a host that defers it has this window.
    """
    host = DeferringHost()
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING

    ctx.set(DB, "mine")  # eager check passed; nothing installed yet (Algorithm 1 Line 18)
    squatter = child_of(ctx, host, name="squatter")
    host.bind(DB, "theirs", squatter)  # the window

    await drain(host)

    assert isinstance(fiber.outcome, AlreadyProvided)
    assert fiber.outcome.provider is squatter
    assert fiber.origin == "iteration"
    assert fiber.target is NoTarget
    assert host.store[DB.own_realm].value == "theirs"  # not overwritten
    assert not [call for call in host.calls if call[0] == "notify"]  # nor notified


async def test_set_is_one_effect_tracked_on_the_fiber(host: FakeHost, fiber: FakeFiber) -> None:
    """Paper line 3118: provision is a `ctx.effect` call and inherits its tracking."""
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING

    ctx.set(DB, "value")
    assert len(fiber.dispose.chain) == 1  # Algorithm 1 Line 17, on the fiber's own cell
    await drain(host)
    assert host.store[DB.own_realm].value == "value"

    await fiber.dispose.run()  # Algorithm 5 Line 26 applies the same slot
    await drain(host)
    assert host.store == frozendict()


# --- Algorithm 1's primitive through the context ----------------------------------------------


async def test_effect_is_armed_on_the_fibers_accumulator(
    host: FakeHost, live: Context, fiber: FakeFiber
) -> None:
    """Table 2's `effectΓ(e)`: synchronous, and the one accumulator is the fiber's."""
    log: list[str] = []

    def callback() -> Effect:
        log.append("install")
        return lambda: log.append("revert")

    live.effect(callback, label="toy")
    assert log == ["install"]  # applied at the call, where its inverse is placed (Theorem 16)
    assert len(fiber.dispose.chain) == 1

    await drain(host)
    assert log == ["install"]

    await fiber.dispose.run()
    await drain(host)
    assert log == ["install", "revert"]


async def test_an_armed_raise_reaches_the_fiber(host: FakeHost, live: Context, fiber: FakeFiber) -> None:
    """§4.4 Failure at the raise, not at teardown: outcome, origin `"iteration"`, divert to ⊥."""
    boom = RuntimeError("no port")

    def callback() -> Effect:
        raise boom

    live.effect(callback, label="server")
    await drain(host)

    assert fiber.outcome is boom
    assert fiber.origin == "iteration"
    assert ("divert", (fiber.uid, NoTarget)) in host.calls
    assert fiber.target is NoTarget


# The three tests below were `xfail(strict=True)` on an `engine.execute` defect found by U11's
# review: Line 2 ran ahead of the guard, so a `value`-shape callback (which `set` and `use` both
# are) was applied and the loop head then discarded the inverse it was holding. Fixed at the
# wave-4 integration by reading the guard once before Line 2, and the markers are gone because
# all three pass against the real `Context` now.


async def test_an_early_disposed_effect_is_never_applied_without_its_inverse(
    host: FakeHost, live: Context
) -> None:
    """OD-6 / line 2225: "never applied" or "applied then reverted" — never a third outcome.

    The handle is disposed as soon as it is returned. A plain callback returning an inverse is
    the shape §1.10a's own worked example has (`ctx.effect(start_server)`), and `ctx.effect`
    has applied it by then, so the outcome is "applied then reverted". `["install"]` alone is
    the third outcome neither permits. (`arm`'s deferred start, where the guard read ahead of
    Line 2 makes it "never applied", is `test_cordis_engine.py`'s.)
    """
    log: list[str] = []

    def callback() -> Effect:
        log.append("install")
        return lambda: log.append("revert")

    handle = live.effect(callback, label="early")
    await handle()
    await drain(host)

    assert log == ["install", "revert"]


async def test_an_early_disposed_set_leaves_nothing_in_the_store(host: FakeHost, fiber: FakeFiber) -> None:
    """The same window through `ctx.set`: the binding outlives every inverse there is."""
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING

    handle = ctx.set(DB, "value")
    await handle()
    await drain(host)

    assert host.store == frozendict()


async def test_an_early_disposed_use_leaves_no_live_child(
    host: FakeHost, live: Context, fiber: FakeFiber
) -> None:
    """§2.4: a `ctx.use` under an already-disarmed parent effect leaves the child never applied.

    Worse than the two above when it fails: the callback's `host.refresh` would start the
    child's lifecycle while the O-Retire closure that would end it is discarded, so no parent
    teardown could reach it. Two wave-4 fixes meet here, and the assertions separate them:

    - `engine.execute` reads the guard ahead of Line 2, so the callback does not run at all.
    - `host.insert` is the callback's, not `instantiate`'s (§2.4), so **no row was registered**
      — which is the stronger claim, and the one the fix actually delivers. With registration
      eager, the child stood in `F_γ` INACTIVE, un-retired and never refreshed, so O-Remove's
      `τ_n = ⊤` premise could never come to hold and nothing could ever drop it.
    """
    child = live.use(bystander, None)
    await fiber.dispose.run()  # the parent's accumulator runs before the callback's first step
    await drain(host)

    assert ("refresh", child.uid) not in host.calls
    assert child.uid not in live.registry
    assert ("insert", child.uid) not in host.calls


@pytest.mark.parametrize("state", [FiberState.UNLOADING, FiberState.INACTIVE])
def test_stale_episode_cannot_install(host: FakeHost, fiber: FakeFiber, state: FiberState) -> None:
    """OD-7: refused on the *state*, synchronously, before `arm` - so nothing is spawned.

    §1.3's epoch is realized by `execute`'s `epoch=` keyword on `reload`'s path, and `arm`'s
    Line-17 push carries no epoch at all, so the refusal a `ctx.effect` caller can get is this
    one. It names the fiber, which `Accumulator.push`'s own `DeadContext(None, ...)` cannot.
    """
    ctx = root_ctx(host, fiber)
    fiber.state = state

    with pytest.raises(DeadContext) as caught:
        ctx.effect(lambda: None, label="late")

    assert caught.value.fiber is fiber
    assert caught.value.state is state
    assert f"#{fiber.uid}" in str(caught.value)
    assert not host.calls  # nothing spawned: the check precedes `arm`
    assert fiber.dispose.chain == ()  # and nothing was pushed onto the dead accumulator


def test_a_dead_fiber_cannot_provide_either(host: FakeHost, fiber: FakeFiber) -> None:
    """`set` reduces to `ctx.effect`, so OD-7's refusal reaches it too, having installed nothing."""
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.UNLOADING

    with pytest.raises(DeadContext):
        ctx.set(DB, "value")

    assert host.store == frozendict()
    assert fiber.dispose.chain == ()


@pytest.mark.parametrize("state", [FiberState.UNLOADING, FiberState.INACTIVE])
def test_a_dead_fiber_draws_no_uid_for_a_use(host: FakeHost, fiber: FakeFiber, state: FiberState) -> None:
    """OD-7 reaches `use` **before** `host.instantiate`, so the refusal leaves no orphan row.

    The refusal is `ctx.effect`'s, and `effect` is the last of §1.10a's four steps — so taking
    it there would register a child that is INACTIVE, never refreshed and not retired, hence
    unremovable by O-Remove (`τ_n = ⊤` fails) while its provision claim stands against
    `plan_insert` for ever. That is the harm §1.10a cites against an eager insert, and `use` is
    where it is still declinable.
    """
    ctx = root_ctx(host, fiber)
    before = dict(host.registry)
    fiber.state = state

    with pytest.raises(DeadContext) as caught:
        ctx.use(db_provider, "one")

    assert caught.value.fiber is fiber
    assert caught.value.state is state
    assert dict(host.registry) == before  # no uid drawn, no row, no standing claim
    assert not host.calls  # `instantiate` was never reached
    assert fiber.dispose.chain == ()


# --- Definitions 23/25/27: the derived contexts ------------------------------------------------


def test_derived_context_needs_no_inverse(host: FakeHost, live: Context, fiber: FakeFiber) -> None:
    """Definition 23: discarding a derived context suffices (paper line 3170)."""
    store = host.store
    calls = tuple(host.calls)
    chain = fiber.dispose.chain

    child = live.isolate(DB, Realm("local")).intercept(SETTINGS, frozendict({"suffix": "!"}))
    assert child is not live
    del child

    assert host.store is store
    assert tuple(host.calls) == calls
    assert fiber.dispose.chain == chain  # nothing tracked, so there is no inverse to run
    assert live.get(DB) is None


def test_derived_operations_are_silent(host: FakeHost, live: Context) -> None:
    """Definitions 23/25/27: `isolate`/`intercept` register no effect and fire no notify."""
    live.isolate(DB)
    live.isolate(CACHE, Realm("shared"))
    live.intercept(SETTINGS, frozendict({"suffix": "!"}))

    assert host.calls == []
    assert not host.tasks


def test_isolate_reassigns(host: FakeHost, fiber: FakeFiber) -> None:
    """Definition 25 / paper line 972: a key already isolated is reassigned, never refused."""
    ctx = root_ctx(host, fiber)
    first, second = Realm("first"), Realm("second")

    once = ctx.isolate(DB, first)
    twice = once.isolate(DB, second)  # no precondition
    assert twice is not once

    host.bind(DB, "at-first", fiber, first)
    assert once.get(DB) == "at-first"
    assert twice.get(DB) is None  # the reassignment moved the resolution

    host.bind(DB, "at-second", fiber, second)
    assert twice.get(DB) == "at-second"
    assert once.get(DB) == "at-first"  # and left the ancestor's alone
    assert ctx.get(DB) is None  # the parent still resolves the diagonal


def test_realms_resolves_through_the_chain_and_is_exact(host: FakeHost, fiber: FakeFiber) -> None:
    """`ContextLike.realms`: `ρ` resolved through the parent chain, total on the keys asked for.

    The protocol member promoted at the wave-4 integration, because `registry.notify` builds
    Algorithm 3 Line 5's test over the *notifying* context's resolved table and reaches a
    context only as a `ContextLike` (§1.2b). Two claims, both of which a chain-ignoring or an
    overlay-shaped implementation fails:

    - **Resolved, not local.** A child that isolated nothing reports the realm its ancestor
      isolated the key at, and a child that isolated the key itself reports its own — which is
      exactly what `ctx.get` resolves through, asserted here against the same contexts.
    - **Exact, not an overlay.** Every key asked for has an entry, and a key no frame isolates
      maps to `key.own_realm` (Definition 24's diagonal) rather than being absent. A caller
      that must compare two rows' realms (`decisions._claims`, `realm_test`) cannot do it with
      a table that leaves the common case out.
    """
    tenant = Realm("tenant")
    root = root_ctx(host, fiber)
    isolated = root.isolate(DB, tenant)
    grandchild = isolated.isolate(LOG, Realm("elsewhere"))  # isolates a *different* key

    assert root.realms(frozenset({DB})) == frozendict({DB: DB.own_realm})
    assert isolated.realms(frozenset({DB})) == frozendict({DB: tenant})
    assert grandchild.realms(frozenset({DB})) == frozendict({DB: tenant})  # inherited

    both = grandchild.realms(frozenset({DB, CACHE}))
    assert both == frozendict({DB: tenant, CACHE: CACHE.own_realm})  # total, diagonal default
    assert grandchild.realms(frozenset()) == frozendict()

    # and the table agrees with what a read through the same context actually resolves
    host.bind(DB, "for-the-tenant", fiber, tenant)
    assert isolated.get(DB) == "for-the-tenant"
    assert root.get(DB) is None


async def test_isolate_draws_a_fresh_realm_by_default(host: FakeHost, fiber: FakeFiber) -> None:
    """Paper line 3171: `realm=None` is "a freshly generated symbol", not the diagonal.

    Fresh **per call**, which is what makes it a drawn symbol rather than one realm per key
    name: a binding installed through one of two sibling isolations is invisible through the
    other, and neither is the diagonal the parent still resolves.
    """
    fiber.provide = frozenset({DB})
    ctx = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING
    host.bind(DB, "diagonal", fiber)
    assert ctx.get(DB) == "diagonal"

    one, other = ctx.isolate(DB), ctx.isolate(DB)
    assert one.get(DB) is None
    assert other.get(DB) is None  # neither resolves to `DB.own_realm`

    one.set(DB, "in-one")
    await drain(host)
    assert one.get(DB) == "in-one"
    assert other.get(DB) is None  # a second call drew a second realm, not the same one
    assert ctx.get(DB) == "diagonal"  # and neither is the parent's


def test_intercept_merges_with_priority(host: FakeHost, fiber: FakeFiber) -> None:
    """Definitions 26/27: `ν` takes priority, the merge is associative, nothing is overwritten."""
    fiber.inject = frozendict({SETTINGS: frozendict({"suffix": "-declared"})})
    ctx = root_ctx(host, fiber)
    host.bind(SETTINGS, "value", fiber)
    assert ctx.get(SETTINGS) == "value-declared"

    once = ctx.intercept(SETTINGS, frozendict({"suffix": "-once"}))
    assert once.get(SETTINGS) == "value-once"  # ι(k) is the right operand: it wins

    widened = once.intercept(SETTINGS, frozendict({"extra": "x"}))
    assert widened.get(SETTINGS) == "value-once"  # a merge, not an overwrite

    again = once.intercept(SETTINGS, frozendict({"suffix": "-again"}))
    assert again.get(SETTINGS) == "value-again"

    chained = ctx.intercept(SETTINGS, frozendict({"suffix": "-x"})).intercept(
        SETTINGS, frozendict({"extra": "y"})
    )
    at_once = ctx.intercept(SETTINGS, frozendict({"suffix": "-x", "extra": "y"}))
    assert chained.get(SETTINGS) == at_once.get(SETTINGS)

    assert ctx.get(SETTINGS) == "value-declared"  # the parent is untouched throughout


# --- §1.4: the sharing rule, all three ways ---------------------------------------------------


async def test_store_is_shared_tables_are_overlaid(host: FakeHost, fiber: FakeFiber) -> None:
    """§1.4 / eq. 64, the three claims copy-on-derive would get wrong.

    One store by reference across the lineage; a child overriding only what it set; and an
    ancestor's **later** write visible from a child derived before it, which is the one
    Algorithm 7's delimiter mechanism rests on (paper lines 3436-3437).
    """
    fiber.provide = frozenset({DB, CACHE})
    parent = root_ctx(host, fiber)
    fiber.state = FiberState.LOADING
    child = parent.isolate(CACHE, Realm("local-cache"))

    # (1) the store is shared by reference: a `set` on the child is visible through the parent
    child.set(DB, "shared")
    await drain(host)
    assert parent.get(DB) == "shared"
    assert host.store[DB.own_realm].value == "shared"

    # (2) deriving leaves the parent's own resolution unchanged at every key
    parent.set(CACHE, "parents")
    await drain(host)
    assert parent.get(CACHE) == "parents"
    assert host.store[CACHE.own_realm].value == "parents"
    assert child.get(CACHE) is None  # the child overrides only what it set

    # (3) an ancestor's LATER write is visible from a child derived before it
    assert child.tag(LOG) is None
    marker = object()
    parent.rewrite(tags=frozendict({LOG: marker}))
    assert child.tag(LOG) is marker

    moved = Realm("moved-db")
    parent.rewrite(realms=frozendict({DB: moved}))
    assert child.get(DB) is None  # the child now resolves DB at `moved`, which holds nothing
    assert parent.get(DB) is None
    assert host.store[DB.own_realm].value == "shared"  # the binding itself is untouched


def test_tag_is_not_reachable_through_the_subscript(host: FakeHost, fiber: FakeFiber) -> None:
    """§1.10a's internal slots: `ctx[δ_k]` is the named method, never a `__getitem__` key."""
    ctx = root_ctx(host, fiber)
    assert ctx.tag(DB) is None

    marker = object()
    ctx.rewrite(tags=frozendict({DB: marker}))
    child = ctx.isolate(CACHE, Realm("c"))

    assert ctx.tag(DB) is marker
    assert child.tag(DB) is marker  # inherited through the chain
    assert child.tag(CACHE) is None  # isolating a key tags nothing

    with pytest.raises(UndeclaredAccess):
        ctx[DB]  # the subscript answers Algorithm 6, not the delimiter table


def test_rewrite_leaves_untouched_tables_alone(host: FakeHost, fiber: FakeFiber) -> None:
    """`rewrite` replaces only the overlays it is handed (§1.10a)."""
    ctx = root_ctx(host, fiber)
    local = Realm("local")
    ctx.rewrite(realms=frozendict({DB: local}), tags=frozendict({DB: "tagged"}))

    host.bind(DB, "isolated", fiber, local)
    assert ctx.get(DB) == "isolated"

    ctx.rewrite(tags=frozendict({DB: "retagged"}))
    assert ctx.tag(DB) == "retagged"
    assert ctx.get(DB) == "isolated"  # the realm overlay was not cleared

    ctx.rewrite(realms=frozendict())
    assert ctx.get(DB) is None  # an explicit empty table does clear it
    assert ctx.tag(DB) == "retagged"


# --- Algorithm 4: use -------------------------------------------------------------------------


async def test_use_delegates_construction_to_the_host(host: FakeHost, live: Context) -> None:
    """Algorithm 4 Lines 7-9: `Context` constructs no `Fiber` (R-E); the host does."""
    child = live.use(db_provider, "one")
    await drain(host)

    assert ("instantiate", child.uid) in host.calls
    assert child.inject == db_provider.inject
    assert child.provide == db_provider.provide
    assert child.name == "db_provider"
    assert child.parent is live  # π: the context it was instantiated on
    assert child.ctx.fiber is child  # Line 8's derived realization
    assert child.uid in live.registry


async def test_use_binds_apply_against_the_derived_context(host: FakeHost, live: Context) -> None:
    """Line 9: `fiber.apply = spec.apply_for(fiber.ctx)`, with `config` already folded in."""
    child = live.use(db_provider, "from-config")
    await drain(host)
    child.state = FiberState.LOADING

    child.apply()  # the bound `e`, run against the child's own context
    await drain(host)

    installed = host.store[DB.own_realm]
    assert installed.value == "from-config"
    assert installed.fiber is child  # it provided through its own context, not its parent's


async def test_use_recheck_does_not_conflict_with_itself(host: FakeHost, live: Context) -> None:
    """§2.4: the re-check must not see the inserting fiber's own `Claim`."""
    child = live.use(db_provider, "one")
    await drain(host)

    assert ("refresh", child.uid) in host.calls  # the callback reached Algorithm 5
    assert live.fiber.outcome is None  # and took no Failure route
    assert child.retired is False


async def test_use_recheck_fails_when_a_claim_lands_in_the_window(host: FakeHost, live: Context) -> None:
    """§2.4: the re-check has content, and it is where the claimant is finally known.

    A conflicting row is registered between `use`'s eager check and the callback's first step.
    The callback must refuse — so the child is never refreshed — and the conflict must name
    both fibers: the holder resolved through the registry, and the fiber being inserted as the
    claimant, which the eager check could not supply.
    """
    child = live.use(db_provider, "one")  # eager check passed; the callback has not run
    squatter = child_of(live, host, provide=frozenset({DB}), name="squatter")

    await drain(host)

    conflict = live.fiber.outcome
    assert isinstance(conflict, ProvisionConflict)
    assert conflict.key is DB
    assert conflict.realm is DB.own_realm
    assert conflict.holder is squatter
    assert conflict.claimant is child  # the re-check's own claimant (§2.4), not `None`
    assert f"#{child.uid}" in str(conflict)
    assert live.fiber.origin == "iteration"
    assert ("refresh", child.uid) not in host.calls  # refused before Algorithm 5

    # And §2.4's preferred order, which the wave-4 integration made reachable by splitting
    # `HostLike.insert` out of `instantiate`: a refused re-check registers **nothing**. This
    # block asserted the opposite until then (`child.uid in live.registry`), pinning the cost of
    # the eager insert — a row left INACTIVE, never refreshed and not retired, so O-Remove's
    # `τ_n = ⊤` premise could never come to hold and `Runtime.remove` could never drop it.
    assert child.uid not in live.registry
    assert ("insert", child.uid) not in host.calls
    assert child.retired is False  # nothing to retire: the row never entered `F_γ`


async def test_a_fiber_retired_before_its_own_o_insert_is_never_inserted(
    host: FakeHost, live: Context, fiber: FakeFiber
) -> None:
    """§2.4: retired in the window, so the callback takes **no O-Insert at all**.

    A `Fiber` object exists from `host.instantiate` onward while its row does not, so
    `fiber.retired` is reachable between `use` arming the effect and the callback running —
    which is the route `Loader._retract` takes on a replacement a `revise` has only armed.
    `arm`'s guard does not close it: the retirement is of the *child*, not a disposal of this
    effect, so the parent's effect is still armed and the callback still runs.

    Inserting then is not O-Insert's conclusion: `γ[n ↦ ⟨d, p, e, π, ∅, ⊥, 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾⟩]` writes
    `τ = ⊥` at a fresh name (paper line 2117). What it produced was Lemma 62(2)'s vestigial row
    — retired, INACTIVE, holding a provision claim — which `_retract` had already decided not
    to O-Remove, so the next O-Insert at those keys raised `ProvisionConflict` against a dead
    fiber nothing could drop. `db_provider` is used rather than `bystander` precisely because
    that claim is the damage, and the second half of the test is the reinsertion the claim used
    to block.
    """
    child = live.use(db_provider, "one")  # eager check passed; the callback has not run
    child.retired = True  # `Fiber.retire`'s monotone write, the half `FiberLike` carries

    await drain(host)

    # No O-Insert: no row, no claim, and the child's lifecycle was never started.
    assert ("insert", child.uid) not in host.calls
    assert child.uid not in live.registry
    assert ("refresh", child.uid) not in host.calls
    assert live.fiber.outcome is None  # a silent skip, not §4.4's Failure route

    # And the claim is genuinely free, which is what the vestigial row used to hold: a second
    # `use` of the same component inserts, exactly as HMR's rollback needs it to.
    replacement = live.use(db_provider, "two")
    await drain(host)

    assert ("insert", replacement.uid) in host.calls
    assert replacement.uid in live.registry
    assert live.fiber.outcome is None

    # The skipped fiber contributed no inverse either: there is no row for an O-Retire to act
    # on, and `retired` is already ⊤, so the parent's teardown must not divert it.
    await fiber.dispose.run()
    assert ("divert", (child.uid, NoTarget)) not in host.calls
    assert ("divert", (replacement.uid, NoTarget)) in host.calls


async def test_the_retirement_test_precedes_o_inserts_premise(host: FakeHost, live: Context) -> None:
    """§2.4: the retired fiber skips **in silence**, even where the re-check would have refused.

    This is the order of the callback's two tests, and it is the only thing that separates
    them. A fiber retired in the window has withdrawn its claim on `DB` by the act of being
    retired, so the window is free for someone else to take — and here a squatter does. With
    the premise read first, the callback raises `ProvisionConflict` and `Context.effect`'s
    `on_raise` writes it to the *parent's* `outcome`, sending a healthy parent down §4.4's
    Failure route over a child that was already out of service and whose keys it no longer
    wants. The retirement is the stronger fact, so it is read first.
    """
    child = live.use(db_provider, "one")  # eager check passed; the callback has not run
    squatter = child_of(live, host, provide=frozenset({DB}), name="squatter")
    child.retired = True

    await drain(host)

    assert live.fiber.outcome is None  # no raise: the retirement answers before the premise
    assert live.fiber.origin == "none"  # so §4.4's `origin` was never written either
    assert ("insert", child.uid) not in host.calls
    assert child.uid not in live.registry
    assert squatter.uid in live.registry  # and the window's new claimant is undisturbed


async def test_use_inverse_retires_the_child_then_diverts() -> None:
    """Definition 52 and §2.4: the inverse *is* O-Retire - `τ` first, then the shared divert."""
    host = RetireProbe()
    parent = FakeFiber(uid=host.fresh_uid(), name="parent", state=FiberState.LOADING)
    host.registry[parent.uid] = parent
    ctx = root_ctx(host, parent)

    child = ctx.use(bystander, None)
    await drain(host)
    assert child.retired is False

    await parent.dispose.run()
    await drain(host)

    assert child.retired is True  # the monotone τ write (paper lines 2956-2957)
    assert (child.uid, True) in host.at_divert  # written BEFORE the divert, not after
    assert ("divert", (child.uid, NoTarget)) in host.calls
    assert child.target is NoTarget  # the explicit ⊥ snapshot, not a recomputation


async def test_use_with_a_cell_reads_the_payload_at_each_episode(host: FakeHost, live: Context) -> None:
    """§1.5/§1.13's `config`-delivery route: `apply_for` is `bind_cell`, not `bind_config`.

    The loader owns one `ConfigCell` per entry and §1.13 says that cell is what
    "`Instantiation.apply_for` closes over", so a payload written into it *after* the
    instantiation is what the next episode's `e` reads - which is how `Loader.apply_config`
    answers line 3418's "reloading only on a material change" without a reload. The frozen
    `config` route is the one above (`..._binds_apply_against_the_derived_context`), and this
    asserts the difference: one `use`, two episodes, two different values in the store.
    """
    cell: ConfigCell[str] = ConfigCell("first")
    child = live.use(db_provider, cell=cell)
    await drain(host)
    child.state = FiberState.LOADING

    child.apply()  # episode one, against the cell as it stands
    await drain(host)
    assert host.store[DB.own_realm].value == "first"

    await child.dispose.run()  # Algorithm 5 Line 26: episode one's inverses, so its slot is free
    await drain(host)
    cell.payload = "second"  # what `apply_config` writes
    child.apply()  # episode two, same `fiber.apply`, no re-instantiation
    await drain(host)

    assert host.store[DB.own_realm].value == "second"


async def test_use_refuses_both_a_config_and_a_cell(host: FakeHost, live: Context) -> None:
    """They are the two alternatives of one argument, so neither is silently preferred."""
    settled = tuple(host.calls)
    with pytest.raises(CordisError) as caught:
        live.use(db_provider, "frozen", cell=ConfigCell("celled"))

    assert "both a `config` and a `cell`" in str(caught.value)
    assert tuple(host.calls) == settled  # refused before `host.instantiate`, like OD-7's
    assert not host.tasks


async def test_provision_disjointness_is_per_realm(host: FakeHost, live: Context) -> None:
    """§4.4 Isolation (paper line 2927): O-Insert's premise is read at `(key, realm)` pairs."""
    first = live.use(db_provider, "one")
    await drain(host)

    settled = tuple(host.calls)
    with pytest.raises(ProvisionConflict) as caught:
        live.use(db_provider, "two")

    # §2.4: the premise is checked eagerly and synchronously, BEFORE `host.instantiate` - so
    # the refusal draws no uid and leaves no dead row holding a provision claim.
    assert tuple(host.calls) == settled
    assert not host.tasks
    assert caught.value.key is DB
    assert caught.value.realm is DB.own_realm
    assert caught.value.holder is first  # the uid resolved through the registry (§2.4)
    assert caught.value.claimant is None  # at the eager check there is no claimant yet
    assert f"#{first.uid}" in str(caught.value)

    elsewhere = Realm("other-db")
    second = live.isolate(DB, elsewhere).use(db_provider, "three")
    await drain(host)

    assert second.uid != first.uid
    assert ("refresh", second.uid) in host.calls  # two realms provide one key independently
    assert live.fiber.outcome is None


async def test_a_use_that_loses_a_concurrent_insert_records_it_on_its_own_fiber(
    host: FakeHost, live: Context
) -> None:
    """§11: the fiber O-Insert's premise refused carries the `ProvisionConflict` itself.

    The test above is the *sequential* shape, where the winner is registered before the loser's
    eager check runs and §1.10a's "the conflict reaches the caller" holds. This is the
    concurrent one, which §1.10a's own argument does not cover: both `use` calls arm before
    either callback runs, so both eager checks read a registry the winner has not inserted into
    yet, and the refusal happens in the *second callback*. `Context.effect`'s `on_raise` charges
    that raise to the **arming** fiber, which for two entries of one `Loader.apply` round is the
    root marker — whose `divert(⊥)` is a no-op at ⊥ and which no `Inspection` projects — so the
    loser was left INACTIVE with `outcome=None`, holding no row, with the only copy of the error
    somewhere nothing reads. It now carries the error in its own right.
    """
    first = live.use(db_provider, "one")
    # The eager check is read off a registry the winner's armed callback has not inserted into
    # yet, so it passes: this is the window the round-level collision lives in.
    second = live.use(db_provider, "two")
    assert second.outcome is None
    await drain(host)

    assert first.uid in host.registry  # the winner took the one `(key, realm)` pair
    assert second.uid not in host.registry  # and the loser never became a row
    assert second.state is FiberState.INACTIVE
    conflict = second.outcome
    assert isinstance(conflict, ProvisionConflict)
    assert conflict.key is DB
    assert conflict.realm is DB.own_realm
    assert conflict.claimant is second  # the re-check names the fiber being inserted (§2.4)
    assert conflict.holder is first
    assert second.origin == "iteration"  # §4.4's Failure route, on the fiber that failed
    # The arming fiber still sees it too: this adds a reader, it does not move the report.
    assert live.fiber.outcome is conflict


async def test_a_broken_realm_table_surfaces_instead_of_reading_as_no_isolation(
    host: FakeHost, live: Context
) -> None:
    """O-Insert's disjointness premise is read through `ContextLike.realms`, and a *failure* of
    that read is a fault, not an answer.

    Both halves of one rule. A row whose Algorithm 4 Line 8 never ran has no realm table at
    all, and "isolates nothing" is the right answer for it — `use`'s eager check is a
    precondition, not a consistency audit, and one half-built row may not refuse everybody
    else's insertion. But the guard was `except Exception`, so *any* failure of a foreign
    `ContextLike` was read the same way: a double whose isolation is broken became a double
    that isolates nothing, and `plan_insert` then compared `(key, own_realm)` pairs for a row
    that may well hold the key elsewhere — silently deciding the premise instead of surfacing
    the fault. Narrowed to `AssertionError`, which is the only exception `Fiber.ctx` raises.
    """
    absent = FakeFiber(uid=50, provide=frozenset({CACHE}), name="half_built")
    assert absent.own_ctx is None  # Algorithm 4 Line 8 never ran for this row
    host.registry[absent.uid] = absent

    # The tolerated half: a `Claim` is still projected for the half-built row — at the diagonal,
    # which is what "isolates nothing" resolves to — and building it must not raise out of the
    # premise. An insertion at another key therefore proceeds.
    inserted = live.use(db_provider, "one")
    await drain(host)
    assert ("refresh", inserted.uid) in host.calls

    class BrokenRealms(Context):
        """A `ContextLike` whose realm table is **broken**, not absent."""

        def realms(self, keys: AbstractSet[Key[Any, Any]], /) -> Any:
            """Fail the way a foreign implementation would, not the way an unbuilt row does."""
            raise RuntimeError("this context cannot resolve its realms")

    faulty = FakeFiber(uid=51, provide=frozenset({LOG}), name="faulty")
    faulty.own_ctx = BrokenRealms(host=host, fiber=faulty)
    host.registry[faulty.uid] = faulty

    with pytest.raises(RuntimeError, match="cannot resolve its realms"):
        live.isolate(DB, Realm("other-db")).use(db_provider, "two")


async def test_use_does_not_raise_before_instantiating_on_a_vacuous_premise(
    host: FakeHost, live: Context
) -> None:
    """A component with an empty `provide` can never conflict, however full the registry is."""
    live.use(db_provider, "one")
    await drain(host)

    one, two = live.use(bystander, None), live.use(bystander, None)
    await drain(host)

    assert one.uid != two.uid
    assert ("refresh", one.uid) in host.calls
    assert ("refresh", two.uid) in host.calls


# --- Algorithm 6: ctx[key] --------------------------------------------------------------------


def test_read_goes_through_the_impl(host: FakeHost, fiber: FakeFiber) -> None:
    """R-C / paper line 1829: one `Impl`, held by reference in the store and in `committed`."""
    fiber.provide = frozenset({LOG})
    provider_ctx = root_ctx(host, fiber)
    entries: list[str] = []
    impl = host.bind(LOG, entries, fiber)
    assert impl.value is entries

    dependent = child_of(provider_ctx, host, inject=frozendict({LOG: None}), name="dependent")
    dependent.committed = frozendict({LOG: impl})
    dependent.state = FiberState.ACTIVE

    assert dependent.committed[LOG] is host.store[LOG.own_realm]

    entries.append("installed")  # the provider mutates the bound value in place
    assert dependent.ctx[LOG] is entries  # read *through* the shared record
    assert dependent.ctx[LOG] == ["installed"]


def test_access_climbs_to_the_declaring_frame(host: FakeHost, fiber: FakeFiber) -> None:
    """§2.6: the walk climbs past a frame that neither commits nor declares, up to the root."""
    fiber.inject = frozendict({DB: None})
    fiber.state = FiberState.ACTIVE
    parent = root_ctx(host, fiber)
    child = child_of(parent, host, name="child")

    with pytest.raises(InactiveAccess) as inactive:
        child.ctx[DB]
    assert inactive.value.fiber is fiber  # the declaring ancestor, NOT the accessor (§1.10a)
    assert f"#{fiber.uid}" in str(inactive.value)

    with pytest.raises(UndeclaredAccess) as undeclared:
        child.ctx[CACHE]
    assert undeclared.value.fiber is fiber  # the root the climb reached

    impl = host.bind(DB, "value", fiber)
    fiber.committed = frozendict({DB: impl})
    assert parent[DB] == "value"
    assert child.ctx[DB] == "value"  # a committed binding wins over the same frame's declaration


def test_access_reports_a_bare_uid_for_an_unregistered_frame(host: FakeHost, fiber: FakeFiber) -> None:
    """§1.10a: `self.registry[uid]` when the uid is still registered, the bare uid otherwise."""
    fiber.inject = frozendict({DB: None})
    ctx = root_ctx(host, fiber)
    host.registry.pop(fiber.uid)

    with pytest.raises(InactiveAccess) as caught:
        ctx[DB]

    assert caught.value.fiber == fiber.uid
    assert f"fiber {fiber.uid} read" in str(caught.value)  # the degraded form: a bare uid


def test_getitem_applies_the_view(host: FakeHost, fiber: FakeFiber) -> None:
    """OD-5 on the mediated path too: `ctx[key]` renders `d(k) ⊕_k ι(k)` like `get` does."""
    fiber.inject = frozendict({SETTINGS: frozendict({"suffix": "-declared"})})
    fiber.state = FiberState.ACTIVE
    ctx = root_ctx(host, fiber)
    fiber.committed = frozendict({SETTINGS: host.bind(SETTINGS, "value", fiber)})

    assert ctx[SETTINGS] == "value-declared"
    assert ctx.intercept(SETTINGS, frozendict({"suffix": "-live"}))[SETTINGS] == "value-live"


def test_contains_agrees_with_the_subscript(host: FakeHost, fiber: FakeFiber) -> None:
    """`in` answers exactly what `ctx[key]` would: Algorithm 6's walk, nothing added.

    Including through an ancestor, which is where the rejected "declared by *this* fiber"
    conjunct would disagree with `__getitem__` and break `if key in ctx: ctx[key]`.
    """
    fiber.inject = frozendict({DB: None})
    fiber.state = FiberState.ACTIVE
    ctx = root_ctx(host, fiber)

    assert DB not in ctx  # declared, nothing committed: Line 5 raises, so `in` is False
    assert CACHE not in ctx  # no frame declares it: Line 6 raises
    assert "db" not in ctx  # not a Key at all

    fiber.committed = frozendict({DB: host.bind(DB, "value", fiber)})
    assert DB in ctx
    assert ctx[DB] == "value"

    row = child_of(ctx, host, name="child")
    derived = row.ctx
    assert isinstance(derived, Context)  # `FiberLike.ctx` is typed as the protocol
    assert DB in derived  # the ancestor's committed frame is what Line 4 returns
    assert derived[DB] == "value"  # and the subscript agrees, which is the whole contract
    assert CACHE not in derived


def test_the_walk_stops_at_a_root_whose_parent_is_absent(host: FakeHost) -> None:
    """Algorithm 6 Line 6 for the root `Runtime.root` builds: `π` is `None`, not a self-loop.

    The marker's `parent` answers `None` rather than a context, and the climb has to read that
    as the chain's end — Line 6 — instead of letting `None.fiber` escape `ctx[key]` as an
    `AttributeError` Algorithm 6 has no route for.
    """
    marker = RootMarker(uid=host.fresh_uid(), inject=frozendict({DB: None}), name="root")
    host.registry[marker.uid] = marker
    ctx = Context(host=host, fiber=marker)
    marker.own_ctx = ctx

    with pytest.raises(InactiveAccess) as declared:  # Line 5 at the root: declared, uncommitted
        ctx[DB]
    assert declared.value.fiber is marker

    with pytest.raises(UndeclaredAccess) as undeclared:  # Line 6: the root declares nothing
        ctx[CACHE]
    assert undeclared.value.fiber is marker

    child = child_of(ctx, host, name="child")
    with pytest.raises(UndeclaredAccess):
        child.ctx[CACHE]  # and the climb reaches that root from below


def test_a_cyclic_parent_chain_terminates(host: FakeHost) -> None:
    """Algorithm 6's `repeat` over a malformed chain ends instead of spinning.

    The printed loop terminates at Line 6, which assumes a chain that reaches the root. A
    `FiberLike` whose parent chain cycles has no root frame, and `resolve_access`' wave-3
    ruling for a chain that runs out is `UndeclaredAccess` naming the last frame reached.
    """
    one = FakeFiber(uid=host.fresh_uid(), name="one")
    two = FakeFiber(uid=host.fresh_uid(), name="two")
    first, second = Context(host=host, fiber=one), Context(host=host, fiber=two)
    one.own_ctx, one.own_parent = first, second
    two.own_ctx, two.own_parent = second, first
    host.registry[one.uid] = one
    host.registry[two.uid] = two

    with pytest.raises(UndeclaredAccess) as caught:
        first[DB]

    assert caught.value.fiber is two  # the last frame the walk reached, resolved to its row


# --- the read-only surface --------------------------------------------------------------------


async def test_registry_is_the_live_domain_and_read_only(host: FakeHost, live: Context) -> None:
    """Table 2's `ctx.registry = dom(F_γ)`, rebuilt on every read and not writable through."""
    assert dict(live.registry) == {live.fiber.uid: live.fiber}

    child = live.use(bystander, None)
    await drain(host)
    assert child.uid in live.registry
    assert live.registry[child.uid] is child

    with pytest.raises(TypeError):
        live.registry[child.uid] = live.fiber  # type: ignore[index]


def test_derive_for_keeps_the_host_and_shares_every_table(host: FakeHost, fiber: FakeFiber) -> None:
    """Algorithm 4 Line 8: only the fiber changes; every table defers to the parent chain."""
    parent = root_ctx(host, fiber)
    local = Realm("local")
    parent.rewrite(realms=frozendict({DB: local}), tags=frozendict({DB: "tagged"}))

    row = child_of(parent, host, name="child")
    derived = row.ctx

    assert isinstance(derived, Context)
    assert derived.host is host
    assert derived.fiber is row
    assert derived.tag(DB) == "tagged"
    host.bind(DB, "isolated", fiber, local)
    assert derived.get(DB) == "isolated"  # the parent's ρ, resolved through the chain
