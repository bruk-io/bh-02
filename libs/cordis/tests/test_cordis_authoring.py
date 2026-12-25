"""`@component` over a plain function and an async generator function, `Deps`/`Dependency`
descriptors (one fixed context chain, per-key static types, `UndeclaredAccess` and
`InactiveAccess` through `conftest`'s `FakeContext`), `bind_config`'s fold at `use` time,
`bind_cell`'s payload round trip through a `ConfigCell`, and the toy catalogue's own shape.

The catalogue tests at the bottom drive each component's real effect through the real
`cordis.effects` algebra, because that is the only way to assert the one property the ledger
exists for: a component's release must live in the **inverse it yields**, not in a `finally`
that a generator runs when its own load finishes. `_drive` below is the shipped
`engine.execute` against an `Accumulator` sink, so what those tests assert is Algorithm 1 as
the runtime actually runs it.
"""

import asyncio
import functools
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, assert_type

import pytest
from libs.cordis.tests.conftest import (
    BUS,
    CACHE,
    COUNTER,
    DB,
    IDS,
    LEFT,
    LOG,
    PORT,
    RIGHT,
    FakeContext,
    FakeFiber,
    FakeHost,
    Ledger,
    ToyConfigFactory,
)
from libs.cordis.tests.cordis_catalogue import CONFLUENT, CYCLE, FAILING, PARTIAL, ToyConfig

from cordis import (
    Accumulator,
    Chain,
    Component,
    ConfigCell,
    Dependency,
    Deps,
    Effect,
    Impl,
    InactiveAccess,
    Inverse,
    Key,
    RecoveryFailed,
    UndeclaredAccess,
    Update,
    advance,
    bind_cell,
    bind_config,
    component,
    execute,
    lifo,
    read_callback,
)


def _built[C](
    apply: Callable[[Any, C], Effect],
    /,
    *,
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
    update: Update[C] | None = None,
) -> Component[C]:
    """`component`, called with the effect function first.

    mypy solves a generic function's type variables at the *outer* call, so `component(...)`
    fixes `C` before it sees the decorated function and `component(inject=(DB,))(apply)` has no
    inferable `C` at all (verified against this repository's mypy). Taking the function as an
    argument puts `C` in one call's parameters, where it is solved from the function's own
    `config` annotation. The tests that are *about* the two-call decorator — the `update` hook's
    `C`, and the error for a nameless callable — call `component` directly.
    """
    return component(inject=inject, provide=provide, name=name, update=update)(apply)


# --- @component ---------------------------------------------------------------------------


def test_plain_function_component_declares_inject_and_provide() -> None:
    def apply(ctx: Any, config: None) -> None:
        return None

    built = _built(apply, inject=(DB,), provide=(CACHE,), name="toy")

    assert isinstance(built, Component)
    assert built.name == "toy"
    assert dict(built.inject) == {DB: None}
    assert built.provide == frozenset({CACHE})
    assert built.apply is apply
    assert built.update is None


def test_async_generator_component_declares_inject_and_provide() -> None:
    async def apply(ctx: Any, config: None) -> AsyncIterator[None]:
        yield None

    built = _built(apply, inject=(DB,), provide=(CACHE,), name="toy_gen")

    assert isinstance(built, Component)
    assert built.name == "toy_gen"
    assert dict(built.inject) == {DB: None}
    assert built.provide == frozenset({CACHE})
    assert built.apply is apply


def test_inject_mapping_carries_declared_metadata() -> None:
    def apply(ctx: Any, config: None) -> None:
        return None

    built = _built(apply, inject={DB: "some-metadata"})

    assert dict(built.inject) == {DB: "some-metadata"}


def test_inject_iterable_gives_each_key_no_metadata() -> None:
    def apply(ctx: Any, config: None) -> None:
        return None

    built = _built(apply, inject=(DB, CACHE))

    assert dict(built.inject) == {DB: None, CACHE: None}


def test_inject_accepts_a_deps_subclasss_collected_keys() -> None:
    """§1.6's "the declaration is written once": `cls.keys` is a `frozenset[Key]`, which is
    the `Iterable[Key]` the signature already takes, so the descriptors are the one
    declaration and `inject` reads them."""

    def apply(ctx: Any, config: None) -> None:
        return None

    built = _built(apply, inject=_ToyDeps.keys)

    assert dict(built.inject) == {DB: None, CACHE: None}


def test_component_name_defaults_to_function_name() -> None:
    def apply(ctx: Any, config: None) -> None:
        return None

    built = _built(apply)

    assert built.name == "apply"


def test_component_with_no_name_and_no_dunder_name_says_what_to_do() -> None:
    """A `functools.partial` is a legal `e` and has no `__name__`; the decorator must say to
    name it rather than raise `AttributeError` from inside itself."""

    def apply(ctx: Any, config: int) -> None:
        return None

    bound: Callable[[Any, int], Effect] = functools.partial(apply)

    with pytest.raises(TypeError, match=r"has no `__name__`"):
        _built(bound)

    assert _built(bound, name="bound").name == "bound"


def test_component_with_no_declarations_has_empty_inject_and_provide() -> None:
    def apply(ctx: Any, config: None) -> None:
        return None

    built = _built(apply)

    assert dict(built.inject) == {}
    assert built.provide == frozenset()


def test_component_carries_its_update_hook() -> None:
    """And `C` is solved from the hook alone, through the two-call decorator as written."""

    def apply(ctx: Any, config: int) -> None:
        return None

    def update(ctx: Any, old: int, new: int) -> bool:
        return old == new

    built = component(update=update)(apply)

    assert_type(built, Component[int])
    assert built.update is update


def test_the_decorated_functions_config_annotation_is_the_components_config_type() -> None:
    """The type `use` checks a configuration against. `assert_type` is read by mypy (part of
    this package's green), which solved `C` to `Never` when the factory was generic in it, so
    that no component could be `use`d with a configuration."""

    @component()
    def configured(ctx: Any, config: int) -> None:
        return None

    @component(provide=(DB,))
    def unconfigured(ctx: Any, config: None) -> None:
        return None

    assert_type(configured, Component[int])
    assert_type(unconfigured, Component[None])
    assert configured.name == "configured"


def test_a_component_is_frozen() -> None:
    """Lemma 59(5): `d_n, p_n, e_n` are never written again."""

    def apply(ctx: Any, config: None) -> None:
        return None

    built = _built(apply, name="frozen")

    with pytest.raises(AttributeError):
        built.name = "renamed"  # type: ignore[misc]


# --- bind_config / bind_cell ----------------------------------------------------------------


async def test_each_call_of_a_bound_callback_builds_a_fresh_iteration() -> None:
    """A reload calls `fiber.apply` again, so the callback must hand back a new `ℑΓ` each
    time rather than a spent one."""
    started: list[int] = []

    async def apply(ctx: Any, config: int) -> AsyncIterator[None]:
        started.append(config)
        yield None

    callback = bind_config(_built(apply), 1)(object())
    first_shape, first_obj = read_callback(callback())
    second_shape, second_obj = read_callback(callback())

    assert (first_shape, second_shape) == ("aiterator", "aiterator")
    assert first_obj is not second_obj

    async with asyncio.timeout(5):
        assert await advance(first_shape, first_obj) == (False, None)
        await first_obj.aclose()
        await second_obj.aclose()

    assert started == [1]  # only the advanced one ran: the second call built an unstarted ℑΓ


def test_bind_config_folds_the_payload_at_use_time() -> None:
    seen: list[int] = []

    def apply(ctx: Any, config: int) -> None:
        seen.append(config)

    callback = bind_config(_built(apply), 1)(object())

    callback()
    callback()

    assert seen == [1, 1]


def test_bind_config_freezes_the_payload_where_bind_cell_follows_it() -> None:
    """The discriminating pair, over one cell. `bind_config` takes the payload *by value* at
    `ctx.use` time, so Lemma 59(5) ("`e_n` … never written again") holds literally; `bind_cell`
    is §5.2.1's named deviation and reads the cell the loader owns on every call."""
    frozen: list[int] = []
    live: list[int] = []

    def freeze(ctx: Any, config: int) -> None:
        frozen.append(config)

    def follow(ctx: Any, config: int) -> None:
        live.append(config)

    cell = ConfigCell(1)
    frozen_callback = bind_config(_built(freeze), cell.payload)(object())
    live_callback = bind_cell(_built(follow), cell)(object())

    cell.payload = 2
    frozen_callback()
    live_callback()

    assert frozen == [1]
    assert live == [2]


def test_bind_cell_reads_the_cells_current_payload_each_call() -> None:
    """§5.2.1: a cell-bound component's callback reads the live cell, so a config revision
    reaches it with no reload."""
    seen: list[int] = []

    def apply(ctx: Any, config: int) -> None:
        seen.append(config)

    cell = ConfigCell(1)
    callback = bind_cell(_built(apply), cell)(object())

    callback()
    cell.payload = 2
    callback()

    assert seen == [1, 2]


def test_a_cell_bound_component_round_trips_a_payload_through_its_update_hook() -> None:
    """§1.5's `config`-delivery pair, on the surface this unit owns: the hook is handed
    `(ctx, old, new)`, answers "applied, do not reload", and the component's own callback then
    reads the new payload with no second application. The loader's dispatch — which calls the
    hook and falls back to `revise` on a `False` — is U16's; this is the round trip it drives.
    """
    seen: list[int] = []
    hook_saw: list[tuple[int, int]] = []

    def apply(ctx: Any, config: int) -> None:
        seen.append(config)

    def update(ctx: Any, old: int, new: int) -> bool:
        hook_saw.append((old, new))
        return True

    built = _built(apply, update=update)
    cell = ConfigCell(1)
    ctx = object()
    callback = bind_cell(built, cell)(ctx)
    callback()

    assert built.update is not None
    old, new = cell.payload, 2
    cell.payload = new
    applied = built.update(ctx, old, new)

    assert applied is True
    assert hook_saw == [(1, 2)]
    assert seen == [1]  # the hook applied it; nothing re-ran the effect function

    callback()
    assert seen == [1, 2]  # and the next application sees the revised payload


def test_bind_config_and_bind_cell_pass_the_same_context_through() -> None:
    seen_ctx: list[object] = []

    def apply(ctx: object, config: int) -> None:
        seen_ctx.append(ctx)

    built = _built(apply)
    marker = object()

    bind_config(built, 1)(marker)()
    bind_cell(built, ConfigCell(1))(marker)()

    assert seen_ctx == [marker, marker]


# --- Deps / Dependency ------------------------------------------------------------------


class _ToyDeps(Deps):
    db = Dependency(DB)
    cache = Dependency(CACHE)


def _context_over(values: Mapping[Key[Any, Any], Any], /) -> FakeContext:
    """A `FakeContext` whose fiber declares exactly `values`' keys."""
    host = FakeHost()
    fiber = FakeFiber(uid=host.fresh_uid(), inject=frozendict({key: None for key in values}))
    ctx = FakeContext(host, fiber, values=dict(values))
    fiber.own_ctx = ctx
    fiber.own_parent = ctx
    return ctx


def test_deps_subclass_collects_its_declared_keys() -> None:
    assert _ToyDeps.keys == frozenset({DB, CACHE})


def test_deps_collects_keys_declared_by_a_base_and_by_a_plain_mixin() -> None:
    """The whole MRO, not the classes up to `Deps`: a mixin that is not a `Deps` subclass sits
    *behind* `Deps` in the linearization, so stopping there would drop its declarations."""

    class _Mixin:
        port = Dependency(PORT)

    class _Child(_ToyDeps, _Mixin):
        log = Dependency(LOG)

    assert _Child.keys == frozenset({DB, CACHE, PORT, LOG})
    assert _ToyDeps.keys == frozenset({DB, CACHE})  # the base is untouched


def test_an_overridden_dependency_declares_one_key_not_two() -> None:
    """`d` is what `decisions.target_view` tests satisfaction against, so a shadowed
    declaration must not leave the fiber waiting on a key it never reads.

    (The override keeps the base's value type — `BUS` and `DB` are both `Key[str]` — because
    the descriptor's own typing is what makes a *narrowing* override a static error, which is
    how it should read to an author and is asserted by this file type-checking at all.)
    """

    class _Overriding(_ToyDeps):
        db = Dependency(BUS)

    assert _Overriding.keys == frozenset({BUS, CACHE})


def test_a_deps_subclass_with_no_descriptors_declares_nothing() -> None:
    class _Empty(Deps):
        pass

    assert _Empty.keys == frozenset()


def test_dependency_class_access_returns_the_descriptor() -> None:
    assert_type(_ToyDeps.db, Dependency[str])
    assert isinstance(_ToyDeps.db, Dependency)
    assert _ToyDeps.db.key is DB


def test_deps_resolves_through_its_own_context() -> None:
    ctx = _context_over({DB: "db-value"})

    deps = _ToyDeps(ctx)

    assert deps.db == "db-value"


def test_deps_reads_through_the_committed_view() -> None:
    """Algorithm 6 Line 4 answers an access out of `fiber.committed`, so the descriptor must
    reach a value the fiber committed and not only a context-local override."""
    host = FakeHost()
    provider = FakeFiber(uid=host.fresh_uid(), provide=frozenset({DB}), name="provider")
    provider_ctx = FakeContext(host, provider)
    provider.own_ctx = provider_ctx
    provider.own_parent = provider_ctx

    impl = Impl(DB, "committed-value", provider, provider_ctx)
    consumer = FakeFiber(
        uid=host.fresh_uid(),
        inject=frozendict({DB: None}),
        committed=frozendict({DB: impl}),
    )
    consumer_ctx = FakeContext(host, consumer)
    consumer.own_ctx = consumer_ctx
    consumer.own_parent = consumer_ctx

    assert _ToyDeps(consumer_ctx).db == "committed-value"


def test_dependency_raises_undeclared_access_for_an_undeclared_key() -> None:
    host = FakeHost()
    fiber = FakeFiber(uid=host.fresh_uid())  # inject defaults to frozendict(): DB undeclared
    ctx = FakeContext(host, fiber)
    deps = _ToyDeps(ctx)

    with pytest.raises(UndeclaredAccess):
        _ = deps.db


def test_dependency_raises_inactive_access_for_a_declared_key_with_no_provider() -> None:
    """§1.6: "a `Deps` built on a context whose fiber has since unloaded gets
    `InactiveAccess`, the same as `ctx[key]`" — a declared key with nothing committed."""
    host = FakeHost()
    fiber = FakeFiber(uid=host.fresh_uid(), inject=frozendict({DB: None}))
    ctx = FakeContext(host, fiber)
    deps = _ToyDeps(ctx)

    with pytest.raises(InactiveAccess):
        _ = deps.db


def test_deps_built_on_one_context_never_resolves_against_another() -> None:
    deps_a = _ToyDeps(_context_over({DB: "a"}))
    deps_b = _ToyDeps(_context_over({DB: "b"}))

    assert deps_a.db == "a"
    assert deps_b.db == "b"


def test_dependency_get_gives_per_key_static_types() -> None:
    """mypy infers `V` through `Dependency[V]`: checked by the mypy run, a no-op at runtime."""

    class _PortDeps(Deps):
        port = Dependency(PORT)

    deps = _PortDeps(_context_over({PORT: 42}))

    assert_type(deps.port, int)
    assert deps.port == 42


# --- the toy catalogue ----------------------------------------------------------------------


@dataclass(slots=True)
class _ToyCtx:
    """The environment a catalogue component meets: the two writes it makes and the reads it
    answers. `Context` itself is U10's and not importable outside `cordis` anyway
    (`cordis-public-api`), so this stands in for the `set`/`use`/`ctx[key]` surface alone and
    decides nothing — every assertion below is about the component, never about this."""

    values: dict[Key[Any, Any], Any] = field(default_factory=dict)
    installs: list[tuple[Key[Any, Any], Any]] = field(default_factory=list)
    children: list[tuple[Component[Any], Any]] = field(default_factory=list)

    def __getitem__(self, key: Key[Any, Any], /) -> Any:
        return self.values[key]

    def set(self, key: Key[Any, Any], value: Any, /) -> None:
        self.installs.append((key, value))
        self.values[key] = value

    def use(self, built: Component[Any], config: Any, /) -> None:
        self.children.append((built, config))


type _Driven = tuple[Chain, BaseException | None]


async def _drive(built: Component[Any], config: ToyConfig, ctx: _ToyCtx, /) -> _Driven:
    """Algorithm 1 Lines 2-8 through the **shipped** `engine.execute`, with an always-true
    guard and an `Accumulator` sink.

    It was a hand-written copy of Algorithm 1's loop while `execute` was a stub, and it had
    already diverged from the shipped semantics in the two places §4.1's OD-6 row pins: a
    `"value"`-shaped component's Line-2 raise propagated out of the copy where `execute`
    *returns* it (for a `"value"` shape Line 2 **is** the step, so its raise is the iteration's
    outcome), and a `CancelledError` came back as a return value where `execute` re-raises it
    (the host's, never an outcome). Driving the real one is what makes these tests assertions
    about the engine rather than about a harness it has moved away from.

    Returns the accumulated `Chain` and the raise, if any, exactly as §2.1 leaves them —
    newest-first (R-A), which is what the ledger assertions below read.
    """
    sink = Accumulator()
    raised = await execute(bind_config(built, config)(ctx), lambda: True, sink)
    return sink.chain, raised


def _satisfied_ctx() -> _ToyCtx:
    """Every key a catalogue component reads, so a drive exercises its body and not a
    `KeyError` out of the environment."""
    return _ToyCtx(
        values={
            DB: "db",
            CACHE: "cache:db",
            BUS: "bus:db",
            PORT: 2,
            LOG: ["log"],
            IDS: 0,
            COUNTER: 0,
            # the cycle's two keys: unsatisfiable in a composition, satisfied by hand here, so
            # each half's own body runs and its inverse can be asserted like any other
            LEFT: "left",
            RIGHT: "right",
        }
    )


def _by_name(partition: tuple[Component[Any], ...], /) -> dict[str, Component[Any]]:
    return {built.name: built for built in partition}


def test_no_two_components_of_a_partition_claim_one_key() -> None:
    """O-Insert's `∀m. p ∩ p_m = ∅` premise (§2.4) is checked at `(key, realm)` pairs, so two
    components of one partition providing one key cannot both be instantiated at one realm —
    a fixture that cannot be loaded as a set is a fixture no suite can use."""
    for partition in (CONFLUENT, PARTIAL, FAILING, CYCLE):
        claimed = [key for built in partition for key in built.provide]
        assert len(claimed) == len(set(claimed)), sorted(key.name for key in claimed)
        # and the names are unique, which is what lets a ledger and `_by_name` key on them
        assert len(_by_name(partition)) == len(partition)


def test_every_key_a_partition_declares_has_a_declarer_of_it_in_the_partition() -> None:
    """Definition 74's support clause reads `p`, not `dom(σ)`: a declared key no component of
    the partition even *claims* is a fiber that can never activate for any input."""
    for partition in (CONFLUENT, PARTIAL, FAILING, CYCLE):
        provided = {key for built in partition for key in built.provide}
        for built in partition:
            assert set(built.inject) <= provided, built.name


def test_the_partitions_extend_confluent() -> None:
    """§4: one component set, four fixtures over it — each wider partition holds all of
    `CONFLUENT` plus what its own §4 role names. Asserted as a subset of names rather than a
    tuple prefix, so adding or reordering a component is not a failure on its own."""
    for partition in (PARTIAL, FAILING, CYCLE):
        assert _by_name(CONFLUENT).keys() <= _by_name(partition).keys()
    assert _by_name(PARTIAL).keys() - _by_name(CONFLUENT).keys() == {
        "maybe_provide_log",
        "consume_log",
    }
    assert _by_name(FAILING).keys() - _by_name(CONFLUENT).keys() == {
        "raises_on_second_iteration",
        "bad_inverse",
    }
    assert _by_name(CYCLE).keys() - _by_name(CONFLUENT).keys() == {
        "left_from_right",
        "right_from_left",
    }


def test_the_cycle_partition_declares_a_real_cycle_and_confluent_declares_none() -> None:
    """§6.5's cycle is a property of the **declarations alone** — which is exactly why §6.5
    says a runtime "can report it when components are loaded" (X-3), and why Definition 72's
    acyclicity can be decided without running anything. So the fixture is checked the way a
    load-time report would check it: `≺` over `(provide, inject)` with no runtime involved.

    Both directions are asserted. `CONFLUENT` must stay acyclic, because Definition 72 is a
    hypothesis of Theorem 73 and Theorem 80 and `CONFLUENT` is the partition those run against,
    so a cycle slipping into it would silently remove both guarantees rather than fail a test.
    """

    def has_cycle(partition: tuple[Component[Any], ...], /) -> bool:
        provider = {key: built.name for built in partition for key in built.provide}
        edges = {built.name: {provider[k] for k in built.inject if k in provider} for built in partition}
        reached = dict(edges)
        for _ in range(len(partition)):  # transitive closure, bounded by the component count
            reached = {n: set(out).union(*(reached[m] for m in out)) for n, out in reached.items()}
        return any(name in out for name, out in reached.items())

    assert has_cycle(CYCLE)
    for acyclic in (CONFLUENT, PARTIAL, FAILING):
        assert not has_cycle(acyclic)


def test_the_catalogue_carries_the_two_keys_a_plain_key_cannot_express() -> None:
    """§4.2 names a provider "whose key is witnessed-commutative (a fresh-id table)" and "a key
    whose `≃_k` forgets a monotone counter". Both are properties of the **key**, uncheckable by
    the port (paper line 1461) and therefore only present in a suite if a fixture declares them,
    so this asserts the declaration reaches the catalogue's own provided keys rather than
    trusting that two more components were added."""
    provided = {key.name: key for built in CONFLUENT for key in built.provide}

    assert provided["ids"].commutative is True
    assert all(not key.commutative for name, key in provided.items() if name != "ids")

    forgetful = provided["counter"]
    assert forgetful.eq is not None
    assert forgetful.eq(1, 2) is True  # `≃_k` forgets the counter; `==` would not
    assert [name for name, key in provided.items() if key.eq is not None] == ["counter"]


async def test_the_two_witness_providers_install_a_value_that_moves(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """Both witness keys would be vacuous if every instantiation installed the same value: a
    `store_equiv` under `==` and one under `≃_K` would agree, and the fixture would separate
    nothing. So the value each one installs is asserted to differ between two instantiations
    under one ledger, while the key's own `eq` still calls the two equivalent."""
    for name, key in (("provide_ids", IDS), ("provide_counter", COUNTER)):
        built = _by_name(CONFLUENT)[name]
        installed: list[Any] = []
        chains: list[Chain] = []
        for _ in range(2):
            ctx = _satisfied_ctx()
            async with asyncio.timeout(5):
                chain, raised = await _drive(built, toy_config(name), ctx)
            assert raised is None, name
            installed.append(dict(ctx.installs)[key])
            # the chain is held rather than run, so the second instantiation draws its value
            # with the first install still standing — which is what makes the two differ
            chains.append(chain)

        assert installed[0] != installed[1], name
        if key.eq is not None:
            assert key.eq(installed[0], installed[1]) is True, name

        for chain in reversed(chains):
            async with asyncio.timeout(5):
                await lifo(chain)
    assert ledger.balanced()


async def test_a_confluent_component_releases_only_when_its_inverse_runs(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """The ledger's whole purpose (§4.2: "so a leaked inverse is observable").

    Both halves matter. A component that released in a `finally` around a bare `yield` would
    come back balanced at the first assertion — its `finally` runs when `execute` takes the
    `__anext__` that ends the generator, during its own *load* — and the ledger would then say
    "balanced" for a fiber that was never unloaded at all.
    """
    for built in CONFLUENT:
        ctx = _satisfied_ctx()
        config = toy_config(built.name)

        async with asyncio.timeout(5):
            chain, raised = await _drive(built, config, ctx)

        assert raised is None, built.name
        assert chain, f"{built.name} yielded no inverse"
        assert ledger.live(built.name) == 1, f"{built.name} released before its inverse ran"

        async with asyncio.timeout(5):
            await lifo(chain)

        assert ledger.live(built.name) == 0, f"{built.name} did not release"
    assert ledger.balanced()


async def test_a_confluent_component_installs_no_key_outside_its_provision(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """Definition 48: "no key outside `p` is one its effect function installs a binding at"."""
    for built in CONFLUENT:
        ctx = _satisfied_ctx()
        async with asyncio.timeout(5):
            chain, raised = await _drive(built, toy_config(built.name), ctx)
            await lifo(chain)

        assert raised is None
        assert {key for key, _ in ctx.installs} <= built.provide, built.name


async def test_the_self_instantiating_parent_uses_one_child(toy_config: ToyConfigFactory) -> None:
    built = _by_name(CONFLUENT)["self_instantiating_parent"]
    ctx = _satisfied_ctx()

    async with asyncio.timeout(5):
        chain, raised = await _drive(built, toy_config(built.name), ctx)
        await lifo(chain)

    assert raised is None
    assert len(ctx.children) == 1
    child, child_config = ctx.children[0]
    assert child.name == "child_noop"
    assert isinstance(child_config, ToyConfig)
    assert child_config.name == f"{built.name}/child"


async def test_the_conditional_provider_installs_its_key_only_when_its_flag_is_set(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """Paper line 3396's legal non-total component, and the gap Definition 76 closes."""
    built = _by_name(PARTIAL)["maybe_provide_log"]

    for flag, installed in ((True, [LOG]), (False, [])):
        ctx = _satisfied_ctx()
        async with asyncio.timeout(5):
            chain, raised = await _drive(built, toy_config("cond", flag=flag), ctx)
            await lifo(chain)

        assert raised is None
        assert [key for key, _ in ctx.installs] == installed
    assert ledger.balanced()


async def test_the_failing_component_keeps_the_inverses_its_completed_steps_produced(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """§2.1/§4.4: the raise is returned with the sink already complete, so a failed load still
    withdraws what its completed iterations installed (Corollary 69 along the Failure route)."""
    built = _by_name(FAILING)["raises_on_second_iteration"]
    ctx = _satisfied_ctx()

    async with asyncio.timeout(5):
        chain, raised = await _drive(built, toy_config(built.name), ctx)

    assert isinstance(raised, RuntimeError)
    assert ledger.live(built.name) == 1

    async with asyncio.timeout(5):
        await lifo(chain)

    assert ledger.live(built.name) == 0


async def test_the_bad_inverse_component_refuses_to_release_and_leaks(
    ledger: Ledger, toy_config: ToyConfigFactory
) -> None:
    """§2.9: `lifo` reports a raising inverse as `RecoveryFailed`, and the acquire this
    component never releases is what makes the leak observable rather than silent."""
    built = _by_name(FAILING)["bad_inverse"]
    ctx = _satisfied_ctx()

    async with asyncio.timeout(5):
        chain, raised = await _drive(built, toy_config(built.name), ctx)

    assert raised is None
    assert chain

    with pytest.raises(RecoveryFailed):
        async with asyncio.timeout(5):
            await lifo(chain)

    assert ledger.live(built.name) == 1
    assert not ledger.balanced()


async def test_every_catalogue_component_yields_a_callable_inverse(toy_config: ToyConfigFactory) -> None:
    """An `Inverse` is `Callable[[], None | Awaitable[None]]`; a component that yielded a value
    would have `fold` drop it (`new is None`) or `lifo` raise on calling it."""
    seen = {built.name: built for partition in (CONFLUENT, PARTIAL, FAILING, CYCLE) for built in partition}
    for built in seen.values():
        ctx = _satisfied_ctx()
        async with asyncio.timeout(5):
            chain, _ = await _drive(built, toy_config(built.name), ctx)

        assert len(chain) == 1, built.name
        inverse: Inverse = chain[0]
        assert callable(inverse)
