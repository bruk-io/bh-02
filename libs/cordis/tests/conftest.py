"""Shared test support: the ledger, the toy keys, the sync clock, and the four fakes.

U1 owns this file and no later unit may touch it, so everything here is **finished, not
stubbed**: `FakeResolver` because U16's loader suite and U18's HMR suite both need a working
one, and `FakeHost`/`FakeFiber`/`FakeContext` because they are what let `fiber.py` and
`context.py` be tested in wave 4 without `registry.py` — the whole point of the design's R-E
protocol split.

The fakes are **test doubles for the three `model` protocols**, not stand-ins for the thing
under test: a `fiber.py` test drives the real `Fiber` against `FakeHost`, and a test that wants
the real registry uses `Runtime`. `_protocol_conformance` below is a static proof that the
three satisfy their protocols — the protocols are not `@runtime_checkable`, so mypy is the only
thing that can check it, and U10/U11 discovering a mismatch three waves later is the expensive
failure mode this guards against.

The three catalogue fixtures import `cordis_catalogue` **inside the fixture body** and **by its
dotted name**: a `conftest.py` that raises at import fails collection for the entire suite, and
a bare `import cordis_catalogue` raises `ModuleNotFoundError` under this repository's
`--import-mode=importlib` with no `pythonpath`.
"""

import asyncio
from collections import Counter
from collections.abc import Coroutine, Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any, Protocol

import pytest

from cordis import (
    Accumulator,
    Callback,
    Component,
    ContextLike,
    Dispose,
    FiberLike,
    FiberState,
    HostLike,
    Impl,
    InactiveAccess,
    Instantiation,
    Key,
    NoTarget,
    NotifyTest,
    Origin,
    Realm,
    Realms,
    Store,
    Target,
    Uid,
    UndeclaredAccess,
    View,
)
from cordis.loader import Resolver

# --- the toy key set -------------------------------------------------------------------
# One key per role the catalogue needs; U4's components declare these by importing them from
# here (`from libs.cordis.tests.conftest import DB`), so the toy vocabulary has one definition.

DB: Key[str] = Key("db")
CACHE: Key[str] = Key("cache")
LOG: Key[list[str]] = Key("log")
BUS: Key[str] = Key("bus")
PORT: Key[int] = Key("port")

# Four keys §4.2's catalogue description needs that a plain `Key(name)` cannot express. They
# live here rather than in `cordis_catalogue`, because `Key` equality is by `name` while
# `own_realm` is drawn per *object* (§1.2): a near-duplicate minted beside the component that
# uses it would compare equal to the key of the same name here and still resolve to a second
# store slot. One `Key` object per name, shared, is the rule the whole toy vocabulary honours.
IDS: Key[int] = Key("ids", commutative=True)
"""Definition 46's **witness, declared** — and declared is all it is.

The paper's representative commutative key is a table of entries where each registration takes
an entry of its own: "the operation draws an identifier for the entry it adds and the inverse it
yields removes that entry, so two registrations name two entries whatever they register: either
order leaves a table that answers every test alike" (paper lines 1474-1480). That is the case
this key *names*. What it holds is one drawn identifier, not the table — the value space is
`int`, because what the catalogue's `provide_ids` does with it is `ctx.set`, a **provision**
(Definition 20) and not an operation of `𝒜_ids`.

**So read the flag as a declaration and nothing more** (clarified at the wave-5 integration,
where this docstring's "two allocations in either order reach the same table" was read as a
claim about the value and found not to be one). `𝒜_ids` is empty: no `Coeffect` anywhere in the
suite carries this key, so Definition 44 holds of it vacuously and nothing in the port computes
with `commutative`. Its whole job is to be the key in the shared vocabulary that *claims* the
witness the port cannot check (paper line 1461, §4.2), which is what
`..._authoring.py::test_the_catalogue_carries_the_two_keys_a_plain_key_cannot_express` asserts.

**A key whose commutativity is actually read needs its own `≃_k`, and this one has none**, so
`≃_ids` falls back to `==`. That is deliberate and is the division the paper draws two paragraphs
later: "where the addresses are outcomes compared by equality, the outcome of a further
allocation separates the two orders" (lines 1489-1496) — a published, equality-compared
identifier is the `open`/lowest-descriptor case, not the commutative one. The suite that *runs*
Definition 44 therefore builds its own `Key[frozenset[int]]` with an `eq` computed from
Definition 31 (`..._independence.py`'s `_TAGS`), and `COUNTER` below is the one key in this
vocabulary whose `≃_k` is observable. Do not add an `eq` here to make the two agree: it would
collapse the distinction `COUNTER` exists to draw, and the authoring test named above pins
`counter` as the only key of the catalogue's provided set that declares one."""

COUNTER: Key[int] = Key("counter", eq=lambda a, b: True)
"""A key whose `≃_k` **forgets a monotone counter** (paper lines 2416-2419: "a monotone
allocator is not rewound"). Every §4.3 property is stated up to `≃_K`, so a suite comparing
stores with `==` would be asserting something the paper does not claim; this key is what makes
the difference between the two comparisons observable."""

LEFT: Key[str] = Key("left")
RIGHT: Key[str] = Key("right")
"""The two keys the deliberate `≺` cycle is built from (§6.5, X-3). They are fresh keys rather
than two of the five above because every one of those is already claimed by a partition, and
two fibers claiming one key at one realm raises `ProvisionConflict` before either is inserted
(O-Insert's disjointness premise, §2.4) — the fixture would not load at all."""

TOY_KEYS: tuple[Key[Any, Any], ...] = (DB, CACHE, LOG, BUS, PORT, IDS, COUNTER, LEFT, RIGHT)


@dataclass(slots=True)
class Ledger:
    """Acquire/release counts per component, for the exactness claims.

    Corollary 69 and Theorem 7 are both "what was installed is what was withdrawn", which over
    a toy component set is this ledger coming back balanced.
    """

    acquired: Counter[str] = field(default_factory=Counter)
    released: Counter[str] = field(default_factory=Counter)

    def acquire(self, name: str, /) -> None:
        """Record that `name` installed something."""
        self.acquired[name] += 1

    def release(self, name: str, /) -> None:
        """Record that `name`'s inverse ran."""
        self.released[name] += 1

    def live(self, name: str, /) -> int:
        """How many of `name`'s installs are still standing."""
        return self.acquired[name] - self.released[name]

    def balanced(self) -> bool:
        """Every install withdrawn exactly once, over every name seen."""
        return all(self.live(name) == 0 for name in self.acquired | self.released)


class FakeClock:
    """A clock that only moves when a test moves it, so no test sleeps and none is flaky."""

    __slots__ = ("time",)

    def __init__(self, start: float = 0.0, /) -> None:
        self.time = start

    def now(self) -> float:
        """The current time."""
        return self.time

    def advance(self, seconds: float, /) -> None:
        """Move the clock forward."""
        self.time += seconds


class FakeResolver:
    """A complete `loader.Resolver`: `load`/`imports` over two dicts.

    `load` raises `KeyError` naming the url for an unknown one rather than returning `None`, so
    a test that mistypes a url fails where it mistyped it. `imports` answers `frozenset()` for a
    url it has no edge list for, which is what an external module looks like to Algorithm 8.
    """

    __slots__ = ("_components", "_imports", "loads")

    def __init__(
        self,
        components: Mapping[str, Component[Any]] | None = None,
        imports: Mapping[str, frozenset[str]] | None = None,
        /,
    ) -> None:
        self._components = dict(components or {})
        self._imports = dict(imports or {})
        self.loads: list[str] = []

    def load(self, url: str) -> Component[Any]:
        """The component a url resolves to, recording the call in `loads`."""
        self.loads.append(url)
        if url not in self._components:
            raise KeyError(f"no component is registered at {url!r}")
        return self._components[url]

    def imports(self, url: str) -> frozenset[str]:
        """The modules `url` directly imports (forward edges only)."""
        return self._imports.get(url, frozenset())

    def define(self, url: str, component: Component[Any], /, *, imports: Iterable[str] = ()) -> None:
        """Register a url, so a test can grow the resolver after it is built."""
        self._components[url] = component
        self._imports[url] = frozenset(imports)


class FakeContext:
    """A minimal `model.ContextLike`: an override table, a tag overlay, and a record of effects.

    `__getitem__` mirrors Algorithm 6's two refusals — `UndeclaredAccess` for a key the fiber
    does not declare, `InactiveAccess` for a declared key with nothing committed — so a test of
    something that reads through a context sees the real errors. It performs no effect: `effect`
    records the callback and hands back a dispose that does nothing, which is what makes this a
    double for the protocol rather than a second engine.

    `values` is a **per-context convenience override, not the store**: the store lives on the
    host (§1.10a), which is `FakeHost.store` and `FakeHost.bind`. The §1.4 sharing rule is a
    claim about the real `Context` and is asserted against it (`test_cordis_context.py`), never
    against this double.

    `tags` is an **overlay resolved through `_parent`**, which is the one piece of §1.4 the
    double does have to carry: a derived context holds only what it set, and a tag written on
    an ancestor *after* a child was derived is visible from that child (eq. 64, paper lines
    3436-3437). A copied tag table would silently make Algorithm 7's delimiter mechanism look
    like it worked for anything tested through `derive_for`.
    """

    __slots__ = ("effects", "isolated", "tags", "values", "_fiber", "_host", "_parent")

    def __init__(
        self,
        host: HostLike,
        fiber: FiberLike,
        /,
        *,
        values: Mapping[Key[Any, Any], Any] | None = None,
        tags: Mapping[Key[Any, Any], object] | None = None,
        isolated: Mapping[Key[Any, Any], Realm] | None = None,
        parent: ContextLike | None = None,
    ) -> None:
        self._host = host
        self._fiber = fiber
        self._parent = parent
        self.values: dict[Key[Any, Any], Any] = dict(values or {})
        self.tags: dict[Key[Any, Any], object] = dict(tags or {})
        self.isolated: dict[Key[Any, Any], Realm] = dict(isolated or {})
        self.effects: list[tuple[Callback, str | None]] = []

    @property
    def fiber(self) -> FiberLike:
        """The fiber this context belongs to."""
        return self._fiber

    @property
    def host(self) -> HostLike:
        """The runtime, as a protocol."""
        return self._host

    def __getitem__[V](self, key: Key[V, Any], /) -> V:
        """Algorithm 6's walk, one frame deep."""
        if key not in self._fiber.inject:
            raise UndeclaredAccess(key, self._fiber)
        if key in self.values:
            value: V = self.values[key]
            return value
        committed = self._fiber.committed
        if committed is not None and key in committed:
            held: V = committed[key].value
            return held
        raise InactiveAccess(key, self._fiber)

    def effect(self, callback: Callback, /, *, label: str | None = None) -> Dispose:
        """Record the callback; perform nothing."""
        self.effects.append((callback, label))

        async def dispose() -> None:
            return None

        return dispose

    def tag(self, key: Key[Any, Any], /) -> object:
        """`ctx[δ_k]`: this context's own overlay, else the parent's, else `None`."""
        if key in self.tags:
            return self.tags[key]
        if self._parent is not None:
            return self._parent.tag(key)
        return None

    def realms(self, keys: AbstractSet[Key[Any, Any]], /) -> Realms:
        """`ρ` resolved through `_parent`, restricted to `keys` (`ContextLike.realms`).

        An overlay resolved through the chain, for the reason `tags` is one: §1.4's sharing
        rule means a derived context holds only what it isolated, and the realm an ancestor
        isolates a key at is the realm the child reads. A key no frame isolates answers
        `key.own_realm`, Definition 24's diagonal, so a double that isolates nothing (the
        default) gives every key its own realm, which is what the real `Context` gives.
        """
        return frozendict({key: self._realm_for(key) for key in keys})

    def _realm_for(self, key: Key[Any, Any], /) -> Realm:
        """One key's realm: this context's overlay, else the parent's, else the diagonal."""
        if key in self.isolated:
            return self.isolated[key]
        if self._parent is not None:
            return self._parent.realms(frozenset({key}))[key]
        return key.own_realm

    def derive_for(self, fiber: FiberLike, /) -> FakeContext:
        """Algorithm 4 Line 8: a child with empty tag and realm overlays over this context."""
        return FakeContext(self._host, fiber, values=self.values, parent=self)


def _no_effect() -> None:
    """A `Callback` that installs nothing — Definition 19's degenerate embedding."""
    return


class FakeFiber:
    """A minimal `model.FiberLike`: Definition 49's fields as plain mutable attributes.

    Mutable attributes and not properties, because Algorithm 5 writes `state`, `target`,
    `committed`, `inertia` and `outcome`, and a protocol attribute is settable-invariant.

    **Deliberately not a dataclass**: a dataclass field whose type is a `Callable` reads as a
    method to mypy, so `FiberLike.apply` ("expected settable variable, got read-only
    attribute") can only be satisfied by a class that assigns it in `__init__` — which is also
    the shape the real `Fiber` has. `_protocol_conformance` below is what caught that.
    """

    uid: Uid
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
    own_ctx: ContextLike | None
    own_parent: ContextLike | None

    def __init__(
        self,
        *,
        uid: Uid = 1,
        inject: frozendict[Key[Any, Any], Any] | None = None,
        provide: frozenset[Key[Any, Any]] = frozenset(),
        name: str = "fake",
        apply: Callback | None = None,
        state: FiberState = FiberState.INACTIVE,
        committed: View | None = None,
        target: Target | NoTarget = NoTarget,
    ) -> None:
        self.uid = uid
        self.inject = inject if inject is not None else frozendict()
        self.provide = provide
        self.name = name
        self.apply = apply if apply is not None else _no_effect
        self.state = state
        self.outcome = None
        self.origin = "none"
        self.retired = False
        self.committed = committed
        self.target = target
        self.inertia = None
        self.dispose = Accumulator()
        # No `ctx.use` armed an entry for a fake row; `FakeHost.instantiate` registers nothing.
        self.enrolment = None
        self.own_ctx = None
        self.own_parent = None

    def __repr__(self) -> str:
        return f"FakeFiber(uid={self.uid}, name={self.name!r}, state={self.state})"

    @property
    def ctx(self) -> ContextLike:
        """The derived realization, written by `FakeHost.instantiate` or by the test itself.

        It raises rather than building one lazily: a fiber whose context was never derived is a
        test that skipped Algorithm 4 Line 8, and a silently-built context would hide it.
        """
        if self.own_ctx is None:
            raise AssertionError("this FakeFiber has no ctx; build it through FakeHost.instantiate")
        return self.own_ctx

    @property
    def parent(self) -> ContextLike:
        """The context this fiber was instantiated on."""
        if self.own_parent is None:
            raise AssertionError("this FakeFiber has no parent; build it through FakeHost.instantiate")
        return self.own_parent

    @property
    def failed(self) -> bool:
        """`outcome is not None` — the FAILED view (R-G)."""
        return self.outcome is not None


class FakeHost:
    """A minimal `model.HostLike`: the store, a uid counter, and a record of every call.

    It decides nothing: `notify`, `refresh` and `divert` append to `calls` and `divert` writes
    the target it was handed, so a test asserts on what the code under test *asked the runtime
    to do*. Anything that needs Algorithm 3 or 5 to really happen uses `Runtime`.
    """

    __slots__ = ("calls", "registry", "tasks", "_store", "_uid")

    def __init__(self, store: Store | None = None, /) -> None:
        self._store: Store = store if store is not None else frozendict()
        self._uid = 0
        self.registry: dict[Uid, FiberLike] = {}
        self.calls: list[tuple[str, Any]] = []
        self.tasks: list[asyncio.Task[Any]] = []

    def fresh_uid(self) -> Uid:
        """A uid drawn fresh and never reused."""
        self._uid += 1
        return self._uid

    @property
    def store(self) -> Store:
        """The one live store."""
        return self._store

    def commit(self, store: Store, /) -> None:
        """Swap the whole store."""
        self._store = store

    def rows(self) -> Iterable[FiberLike]:
        """`dom(F_γ)`, unfiltered by lifecycle state."""
        return tuple(self.registry.values())

    def bind(self, key: Key[Any, Any], value: Any, fiber: FiberLike, realm: Realm | None = None) -> Impl[Any]:
        """Put one `Impl` in the store, the way a `set` would, for a test that needs a binding."""
        impl = Impl(key, value, fiber, fiber.ctx)
        self._store = frozendict({**self._store, realm or key.own_realm: impl})
        return impl

    def instantiate(self, on: ContextLike, spec: Instantiation, /) -> FakeFiber:
        """Algorithm 4 Lines 7-9: the fiber, its derived context, and its bound `apply`.

        **It registers nothing** — that is `insert`, O-Insert's own conclusion (§2.4).
        """
        fiber = FakeFiber(
            uid=self.fresh_uid(),
            inject=spec.inject,
            provide=spec.provide,
            name=spec.name,
        )
        fiber.own_parent = on
        fiber.own_ctx = on.derive_for(fiber)
        fiber.apply = spec.apply_for(fiber.own_ctx)
        self.calls.append(("instantiate", fiber.uid))
        return fiber

    def insert(self, fiber: FiberLike, /) -> None:
        """O-Insert: put the row in `F_γ`, once `use`'s callback has re-checked the premise."""
        self.registry[fiber.uid] = fiber
        self.calls.append(("insert", fiber.uid))

    def remove(self, fiber: FiberLike, /) -> None:
        """O-Remove: drop the row."""
        self.registry.pop(fiber.uid, None)
        self.calls.append(("remove", fiber.uid))

    def notify(
        self,
        ctx: ContextLike,
        keys: AbstractSet[Key[Any, Any]],
        test: NotifyTest | None = None,
        /,
    ) -> frozenset[FiberLike]:
        """Record the notification; refresh nothing."""
        self.calls.append(("notify", frozenset(keys)))
        return frozenset()

    def refresh(self, fiber: FiberLike, /) -> None:
        """Record the refresh."""
        self.calls.append(("refresh", fiber.uid))

    def divert(self, fiber: FiberLike, target: Target | NoTarget, /) -> None:
        """Record the diversion and write the target, which is Algorithm 5 Line 4's own write."""
        fiber.target = target
        self.calls.append(("divert", (fiber.uid, target)))

    def spawn[T](
        self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False, eager: bool = False
    ) -> asyncio.Task[T]:
        """A real task, kept in `tasks` so a test can await it."""
        task = asyncio.get_running_loop().create_task(coro, eager_start=eager)
        self.tasks.append(task)
        self.calls.append(("spawn", undoing))
        return task

    def spawn_transition(self, coro: Coroutine[Any, Any, None], /) -> asyncio.Task[None]:
        """`spawn`, with the call recorded as a transition."""
        task = self.spawn(coro)
        self.calls.append(("spawn_transition", None))
        return task


def _protocol_conformance() -> tuple[FiberLike, ContextLike, HostLike, Resolver]:
    """A static proof that the four fakes satisfy the protocols they stand in for.

    The three `model` protocols and `loader.Resolver` are not `@runtime_checkable`, so an
    `isinstance` check cannot do this and mypy's return-type check is what makes it a fact.
    Nothing calls it; it exists to fail the type check the moment a fake drifts from its
    protocol. `FakeResolver` is in here because U16's loader suite and U18's HMR suite both
    drive the real `Loader` against it, three and four waves after this file was written.
    """
    host = FakeHost()
    fiber = FakeFiber()
    ctx = FakeContext(host, fiber)
    fiber.own_ctx = ctx
    fiber.own_parent = ctx
    return fiber, ctx, host, FakeResolver()


@pytest.fixture
def ledger() -> Ledger:
    """A fresh acquire/release ledger."""
    return Ledger()


class ToyConfigFactory(Protocol):
    """Builds one catalogue component's `ToyConfig` against this test's `ledger`."""

    def __call__(self, name: str, /, *, flag: bool = True) -> Any: ...


@pytest.fixture
def toy_config(ledger: Ledger) -> ToyConfigFactory:
    """The canonical way to configure a catalogue component (§4.2).

    `cordis_catalogue.ToyConfig` is "the only channel a catalogue component has back to a
    test's `Ledger`" (that module's own docstring): a `@component`-decorated function takes
    only `(ctx, config)`, and the ledger is not one of the toy keys. Every suite that drives a
    catalogue component therefore needs it, so it is handed out here beside the four partition
    fixtures rather than spelled `ToyConfig(name=..., ledger=ledger)` once per test.

    The return is `Any` because the catalogue is imported **inside** the fixture body, the way
    the partition fixtures are: `conftest` is what `cordis_catalogue` reaches for its toy keys,
    so a module-scope import here would be a cycle, and a `conftest.py` that raises at import
    fails collection for the whole suite.
    """
    from libs.cordis.tests import cordis_catalogue

    def build(name: str, /, *, flag: bool = True) -> Any:
        return cordis_catalogue.ToyConfig(name=name, ledger=ledger, flag=flag)

    return build


@pytest.fixture
def clock() -> FakeClock:
    """A clock that moves only when the test moves it."""
    return FakeClock()


@pytest.fixture
def resolver() -> FakeResolver:
    """An empty resolver a test fills with `define`."""
    return FakeResolver()


@pytest.fixture
def host() -> FakeHost:
    """A `HostLike` that records what it was asked to do."""
    return FakeHost()


@pytest.fixture
def fiber(host: FakeHost) -> FakeFiber:
    """A fresh `FiberLike` with its `FakeContext`, as Definition 49's initial tuple."""
    row = FakeFiber(uid=host.fresh_uid())
    ctx = FakeContext(host, row)
    row.own_ctx = ctx
    row.own_parent = ctx
    host.registry[row.uid] = row
    return row


@pytest.fixture
def confluent() -> tuple[Component[Any], ...]:
    """Total, never-failing components: Theorem 80, Lemma 79, the static-load comparison."""
    from libs.cordis.tests import cordis_catalogue

    return cordis_catalogue.CONFLUENT


@pytest.fixture
def partial() -> tuple[Component[Any], ...]:
    """`confluent` plus a conditionally-provisioning component: Lemma 77's negative case."""
    from libs.cordis.tests import cordis_catalogue

    return cordis_catalogue.PARTIAL


@pytest.fixture
def failing() -> tuple[Component[Any], ...]:
    """`confluent` plus a raising iteration and a bad inverse: the §4.4 Failure suite."""
    from libs.cordis.tests import cordis_catalogue

    return cordis_catalogue.FAILING


@pytest.fixture
def cycle() -> tuple[Component[Any], ...]:
    """`confluent` plus a deliberate `≺` cycle: §6.5's "permanently inactive", and X-3.

    **A suite over this fixture may not assert Theorem 73 or Theorem 80**: Definition 72's
    acyclicity is a *hypothesis* of both, so a cycle does not falsify them, it removes them.
    What it is for is the behaviour §6.5 fixes — the two involved fibers stay INACTIVE for
    ever, with no error and no special case anywhere in `refresh` or `notify` — and the fact
    that this is indistinguishable at runtime from waiting on a row nothing added yet, which
    is why §6.5 says a report belongs at load time over the declarations alone.
    """
    from libs.cordis.tests import cordis_catalogue

    return cordis_catalogue.CYCLE
