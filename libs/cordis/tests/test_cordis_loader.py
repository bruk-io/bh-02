"""Entries → fibers, `group`, `include` (JSON by default, any parser by injection), managed
realms and their reclamation, Algorithm 7's shell at its endpoint against `revise`, and
`enable` as a revision rather than an un-retire.

Every test drives the **real** `Runtime` and the **real** `Loader` over `conftest`'s
`FakeResolver`, which is the one seam §1.13 makes a `Protocol`: a url is a string in a
configuration file, and what it resolves to is the host's business. Nothing here asserts on a
fake's own behaviour — the assertions are over the live store, the live registry and the
`Ledger` each component reports its acquires and releases to.

Four mechanisms this file uses repeatedly:

- **`quiesce`** is §4.2's barrier: `idle()` *and* `settle()` until nothing is in flight,
  because quiescence is the fiber-level transition and an armed `ctx.effect` iterator is not
  counted (§1.10c). Every wait in this file is bounded by `asyncio.timeout(PATIENCE)`, so a
  hang is a failure rather than a stuck suite.
- **`bindings`** projects the live store to `{(realm label, key name): value}` and
  `equivalent` compares two such projections through each key's own `≃_k`. It is keyed by the
  realm's *label* rather than by the `Realm` atom because the endpoint tests compare two
  **separate runtimes**, whose atoms are distinct objects by construction (§1.2) — and it is
  keyed by the realm at all because `calculus.store_equiv` is not usable here: it reads a
  `calculus.State` and projects by `impl.key`, discarding the realm, which is the one thing a
  reassignment changes. So this comparison is *stronger* than `≃_K` in exactly that respect
  and equal to it elsewhere.
- **`Spec`** is every component's config: a name, the shared `Ledger`, a value, a `seen` dict
  the component publishes its own observations into (the channel a test reads a child fiber's
  view through, without reaching into a `_name`), an optional gate a step blocks on, and the
  `accept` an `update` hook answers with.
- **`tree`/`isolated`** build the configuration records, and the same `Spec` object is reused
  across two trees wherever a test does *not* mean to signal a `config` change:
  `reconcile_entry` compares `config` by equality and a `Spec` carries a `seen` dict the
  component mutates, so a freshly built twin of a loaded entry's config is unequal to it.
"""

import asyncio
import datetime
import gc
import json
import weakref
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import pytest
from libs.cordis.tests.conftest import (
    BUS,
    CACHE,
    DB,
    FakeContext,
    FakeFiber,
    FakeHost,
    FakeResolver,
    Ledger,
)

from cordis import (
    Component,
    Context,
    CordisError,
    Effect,
    Fiber,
    FiberLike,
    FiberState,
    Inspection,
    Inverse,
    Key,
    NoTarget,
    ProvisionConflict,
    Realm,
    Runtime,
    UnknownKey,
    component,
)
from cordis.composition import Entry, Tree, format_tree
from cordis.loader import IncludeConfig, Loader, boot, group, include, read_tree

PATIENCE = 5.0
"""The outer bound on every wait here. No test sleeps for timing; the gates are
`asyncio.Event`s a test opens, so this only ever fires on a genuine hang."""

TURNS = 8
"""Event-loop turns a test yields for while an armed effect reaches its own first step.

`ctx.effect` is synchronous and spawns (Algorithm 1 Line 11, footnote 2), so a fiber a
reconciliation has just issued is not LOADING yet when `apply` returns. Nothing *asserts* on a
count of turns: each use is followed by an assertion on the state the turns were waited for, so
too few turns is a failure and too many is only slower."""


# --- the toy key this file adds, and why it is not in `conftest` ----------------------------
# §4's toy vocabulary has no key with a metadata monoid and a view, which is what
# `test_metadata_is_in_place` needs to observe `ι(k)` at all (OD-5: interception reaches a
# value through `σ(k)(d(k) ⊕_k ι(k))` at access time). `conftest.py` is U1's and no later unit
# may touch it, so the key lives here — one object, used by one file, which is the sharing rule
# `cordis.keys` states.


class _Last:
    """`(ℳ_k, ⊕_k, ε_k)` for a string tag, right-biased (Definition 27, paper line 3175)."""

    empty = ""

    def merge(self, left: str, right: str, /) -> str:
        """`⊕_k` — the interception's own metadata wins where both sides have one."""
        return right or left


TAGGED: Key[str, str] = Key("tagged", metadata=_Last(), view=lambda value, meta: f"{value}{meta}")
"""A key whose `view` renders `d(k) ⊕_k ι(k)` into the value, so an interception is readable."""


# --- the components written for this file --------------------------------------------------


@dataclass(frozen=True, slots=True)
class Spec:
    """Every component's config here (the module docstring says what each field is for)."""

    name: str
    ledger: Ledger
    value: str = "value"
    seen: dict[str, Any] = field(default_factory=dict)
    gate: asyncio.Event | None = None
    accept: bool = True


def written(
    *,
    inject: Iterable[Key[Any, Any]] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
    update: Callable[[Any, Spec, Spec], bool] | None = None,
) -> Callable[[Callable[[Any, Spec], Effect]], Component[Spec]]:
    """`@component` with this file's own config type fixed, which is what keeps it checked.

    `component` is a two-call decorator and mypy solves a generic function's type variables at
    the *outer* call, so `component(provide=(DB,))` would fix `C` before it ever saw the
    decorated function and every component below would be a `Component[Never]`. Naming the
    concrete config in this return type solves `C` from that context instead — the same fix
    `cordis_catalogue._toy` makes in the one shape a decorator can take.
    """
    return component(inject=inject, provide=provide, name=name, update=update)


def releasing(spec: Spec, /) -> Inverse:
    """The inverse every component below yields: release exactly what it acquired, once."""

    def release() -> None:
        spec.ledger.release(spec.name)

    return release


@written(provide=(DB,), name="provide_db")
async def provide_db(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider of `DB` and nothing else."""
    spec.ledger.acquire(spec.name)
    ctx.set(DB, spec.value)
    yield releasing(spec)


@written(inject=(DB,), name="consume_db")
async def consume_db(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A consumer of `DB`, which records what it read."""
    spec.ledger.acquire(spec.name)
    spec.seen["db"] = ctx[DB]
    yield releasing(spec)


@written(inject=(DB,), name="witness_db")
async def witness_db(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A consumer whose inverse records whether its provider `p` had already been reverted."""
    spec.ledger.acquire(spec.name)

    def release() -> None:
        spec.seen["provider_live_at_release"] = spec.ledger.live("p")
        spec.ledger.release(spec.name)

    yield release


@written(inject=(DB,), name="slow_consume_db")
async def slow_consume_db(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A consumer whose load blocks at a gate the test opens: a reload held in flight."""
    spec.ledger.acquire(spec.name)
    spec.seen["db"] = ctx[DB]
    if spec.gate is not None:
        async with asyncio.timeout(PATIENCE):
            await spec.gate.wait()
    yield releasing(spec)


@written(inject=(DB,), name="lingering_consume_db")
async def lingering_consume_db(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A consumer whose inverse takes some turns of the loop, so its provider's unload waits."""
    spec.ledger.acquire(spec.name)
    spec.seen["db"] = ctx[DB]

    async def release() -> None:
        for _ in range(TURNS):
            await asyncio.sleep(0)
        spec.ledger.release(spec.name)

    yield release


@written(name="maker")
async def maker(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """Instantiates a provider of `DB` of its own where its value says `with`, and declares no hook."""
    spec.ledger.acquire(spec.name)
    if spec.value == "with":
        ctx.use(provide_db, Spec(name=f"{spec.name}/child", ledger=spec.ledger, value="child"))
    yield releasing(spec)


@written(provide=(DB,), name="once_db")
async def once_db(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider that installs its binding on its first episode only."""
    spec.ledger.acquire(spec.name)
    if not spec.seen.get("installed"):
        spec.seen["installed"] = True
        ctx.set(DB, spec.value)
    else:
        for _ in range(TURNS):  # still loading while another entry settles where this one was
            await asyncio.sleep(0)
    yield releasing(spec)


@written(provide=(DB,), name="slow_release_db")
async def slow_release_db(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider whose **inverse** blocks at a gate the test opens: an unload held in flight.

    `slow_consume_db` holds a *load* at a gate, which is the window Algorithm 7's splice is
    measured against. The cancellation tests (§11.8) need the other half: a round that has
    already taken the entry out of service and is waiting for its recovery to finish, which is
    where `_retract`'s and `_leave`'s own `await fiber` sit. Opening the gate after the
    cancellation is what lets the composition quiesce, so the test asserts on a settled state
    rather than on a stuck one.
    """
    spec.ledger.acquire(spec.name)
    ctx.set(DB, spec.value)

    async def release() -> None:
        if spec.gate is not None:
            async with asyncio.timeout(PATIENCE):
                await spec.gate.wait()
        spec.ledger.release(spec.name)

    yield release


@written(provide=(DB,), name="provide_db_with_child")
async def provide_db_with_child(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider that instantiates one dependent **of its own** (Algorithm 4).

    The child is derived from this fiber's context, which is derived from the entry's frame, so
    it is the `own`-agreeing dependent of eq. 64: it moves with the binding. Its own spec is
    published into `seen["child"]`, which is how a test reads what the child saw.
    """
    spec.ledger.acquire(spec.name)
    ctx.set(DB, spec.value)
    child = Spec(name=f"{spec.name}/child", ledger=spec.ledger)
    spec.seen["child"] = child
    ctx.use(consume_db, child)
    yield releasing(spec)


@written(inject=(CACHE,), name="consume_cache")
async def consume_cache(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A consumer of `CACHE`, for the dependents of a *spliced* binding.

    Its own inverse records what it read at teardown, which is Theorem 70's third clause (paper
    line 3288: "a fiber reads the same bindings for as long as it is loaded, its own teardown
    included") and is what makes a notification that never reached it visible as the absence of
    that record rather than only as a lifecycle tag.
    """
    spec.ledger.acquire(spec.name)
    spec.seen["cache"] = ctx[CACHE]

    def release() -> None:
        spec.seen["at_release"] = ctx[CACHE]
        spec.ledger.release(spec.name)

    yield release


@written(provide=(DB, CACHE), name="provide_two")
async def provide_two(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider at two keys, which a reassignment moves in **one** round."""
    spec.ledger.acquire(spec.name)
    ctx.set(DB, spec.value)
    ctx.set(CACHE, f"cache:{spec.value}")
    yield releasing(spec)


@written(provide=(DB, CACHE), name="pin_two")
async def pin_two(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider at two keys that **pins the realm it installs at**, when told one.

    This is the "provider that does not reinstall [at the new realm]" Algorithm 7 Lines 12-14
    are computed for, and the only shape that reaches them: under OD-12(a) Line 9 is a full
    unload-then-reload, so an ordinary provider's own `set` inverse empties `s₁` and its reload
    installs at `ρ'(k)` — leaving the splice loop nothing to do. A provider that calls
    `ctx.isolate(k, s₁)` itself overrides `ρ'` and reinstalls at `s₁`, so Line 10 finds the old
    slot occupied and the new one free, which is Line 12's premise.

    The realms arrive through `seen` because a component cannot name the loader's own shared
    realm any other way: the test reads them off `loader.realms` after the boot and writes them
    in, so the *second* episode is the pinned one. `Spec` is frozen and `seen` is not, which is
    what makes that a config mutation rather than a config *change* (`reconcile_entry` compares
    `config` by equality, and the object is the same one).
    """
    spec.ledger.acquire(spec.name)
    at_db, at_cache = spec.seen.get("pin_db"), spec.seen.get("pin_cache")
    (ctx if at_db is None else ctx.isolate(DB, at_db)).set(DB, spec.value)
    (ctx if at_cache is None else ctx.isolate(CACHE, at_cache)).set(CACHE, f"cache:{spec.value}")
    yield releasing(spec)


@written(provide=(TAGGED,), name="provide_tagged")
async def provide_tagged(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider at the key whose `view` renders the effective metadata."""
    spec.ledger.acquire(spec.name)
    ctx.set(TAGGED, spec.value)
    yield releasing(spec)


@written(inject=(TAGGED,), name="read_tagged")
async def read_tagged(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A consumer that publishes **a context derived from its own** into `seen`.

    The derived one intercepts a *different* key; `read_guarded` covers the same-key case.
    """
    spec.ledger.acquire(spec.name)
    spec.seen["ctx"] = ctx.intercept(BUS, "unrelated")
    spec.seen["tagged"] = ctx[TAGGED]
    yield releasing(spec)


class _Union:
    """`(ℳ_k, ⊕_k, ε_k)` for a set of restrictions: nothing merged on is ever dropped."""

    empty: Iterable[str] = frozenset()

    def merge(self, left: Iterable[str], right: Iterable[str], /) -> frozenset[str]:
        """`⊕_k`, the union. An entry writes its metadata as whatever iterable it parsed."""
        return frozenset(left) | frozenset(right)


GUARDED: Key[str, Iterable[str]] = Key(
    "guarded", metadata=_Union(), view=lambda value, rules: f"{value}{sorted(rules)}"
)
"""A key an interception **restricts**: the value renders every rule it is read under."""


@written(provide=(GUARDED,), name="provide_guarded")
async def provide_guarded(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A provider at the restricted key."""
    spec.ledger.acquire(spec.name)
    ctx.set(GUARDED, spec.value)
    yield releasing(spec)


@written(inject=(GUARDED,), name="read_guarded")
async def read_guarded(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A consumer that publishes its context and one derived with an interception of its own."""
    spec.ledger.acquire(spec.name)
    spec.seen["ctx"] = ctx
    spec.seen["derived"] = ctx.intercept(GUARDED, frozenset({"mine"}))
    yield releasing(spec)


def tracked_update(ctx: Any, old: Spec, new: Spec) -> bool:
    """§1.5's `update(ctx, old, new)` hook: apply the payload in place, or ask for a reload."""
    assert old.name == new.name
    new.seen["live"] = new.value
    return new.accept


@written(name="tracked", update=tracked_update)
async def tracked(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """A component declaring a `config` hook: its live payload is `seen["live"]`."""
    spec.ledger.acquire(spec.name)
    spec.seen["live"] = spec.value

    def undo() -> None:
        spec.seen.pop("live", None)
        spec.ledger.release(spec.name)

    yield undo


@written(name="tracked_slow", update=tracked_update)
async def tracked_slow(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """`tracked` whose inverse blocks at the gate: a revision its hook asked for, held open."""
    spec.ledger.acquire(spec.name)

    async def undo() -> None:
        if spec.gate is not None:
            async with asyncio.timeout(PATIENCE):
                await spec.gate.wait()
        spec.ledger.release(spec.name)

    yield undo


def touchy_update(ctx: Any, old: Spec, new: Spec) -> bool:
    """An `update` hook that **raises the first time it is called** and applies after that.

    §1.5 gives the hook three answers — `True`, `False`, or no hook at all — and says nothing
    about a raise, which is an ordinary component bug: a payload the component cannot read. The
    round it is in raises out of `apply`, and what §11.8 is about is the *record* it leaves
    behind. A transient failure is the shape that makes the difference observable.
    """
    if not new.seen.get("tried"):
        new.seen["tried"] = True
        raise CordisError(f"{new.name}'s update hook cannot read this payload")
    new.seen["live"] = new.value
    return True


@written(name="touchy", update=touchy_update)
async def touchy(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """`tracked`, with the hook that raises once (`touchy_update` says why)."""
    spec.ledger.acquire(spec.name)
    spec.seen["live"] = spec.value

    def undo() -> None:
        spec.seen.pop("live", None)
        spec.ledger.release(spec.name)

    yield undo


@written(name="untracked")
async def untracked(ctx: Any, spec: Spec) -> AsyncIterator[Inverse]:
    """The same component declaring **no** hook: a `config` change goes through `revise`."""
    spec.ledger.acquire(spec.name)
    spec.seen["live"] = spec.value

    def undo() -> None:
        spec.seen.pop("live", None)
        spec.ledger.release(spec.name)

    yield undo


def fixed(base: Component[Spec], spec: Spec, /) -> Component[Spec]:
    """`base` with its config fixed, for an entry read out of a configuration **file**.

    A file carries JSON and this file's `Spec` does not (it holds a `Ledger` and an
    `asyncio.Event`), so an `include`d entry cannot name one. Fixing it at the component is
    what `bind_config` does one step later, and it keeps the on-disk format honest rather than
    teaching `composition` about a test type.
    """
    inner = base.apply

    def apply(ctx: Any, _folded: Any) -> Effect:
        return inner(ctx, spec)

    return replace(base, apply=apply)


CATALOGUE: dict[str, Component[Any]] = {
    "toy:provide_db": provide_db,
    "toy:consume_db": consume_db,
    "toy:consume_cache": consume_cache,
    "toy:slow_consume_db": slow_consume_db,
    "toy:witness_db": witness_db,
    "toy:lingering_consume_db": lingering_consume_db,
    "toy:maker": maker,
    "toy:declining_maker": replace(maker, update=lambda ctx, old, new: False),
    "toy:once_db": once_db,
    "toy:slow_release_db": slow_release_db,
    "toy:provide_db_with_child": provide_db_with_child,
    "toy:provide_two": provide_two,
    "toy:pin_two": pin_two,
    "toy:provide_tagged": provide_tagged,
    "toy:read_tagged": read_tagged,
    "toy:provide_guarded": provide_guarded,
    "toy:read_guarded": read_guarded,
    "toy:tracked": tracked,
    "toy:tracked_slow": tracked_slow,
    "toy:touchy": touchy,
    "toy:untracked": untracked,
    "cordis:group": group,
    "cordis:include": include,
}
"""The url → component table every `FakeResolver` in this file is built from."""


# --- the harness ---------------------------------------------------------------------------


@pytest.fixture
def resolver() -> FakeResolver:
    """A resolver over this file's components, keyed by url (Definition 81)."""
    return FakeResolver(CATALOGUE)


@pytest.fixture
def ledger() -> Ledger:
    """A fresh acquire/release ledger."""
    return Ledger()


def tree(*entries: Entry, **children: Tree) -> Tree:
    """A configuration tree from its entries and named sub-configurations."""
    return Tree(entries=entries, children=frozendict(children))


def isolated(entry_id: str, url: str, spec: Spec, realms: dict[str, bool | str], /) -> Entry:
    """One entry carrying an `isolate` annotation, for the reassignment tests."""
    return Entry(id=entry_id, url=url, isolate=frozendict(realms), config=spec)


def bindings(runtime: Runtime, keys: Iterable[Key[Any, Any]], /) -> dict[tuple[str, str], Any]:
    """The live store as `{(realm label, key name): value}`, restricted to `keys`.

    The module docstring says why it is keyed by the realm's label and why
    `calculus.store_equiv` is not what the endpoint tests compare at.

    **Definition 24's diagonal reads as the key's own name**, so an un-isolated `db` shows up
    as `("db", "db")` rather than `("", "db")`: `Key.own_realm` carries the key's name (§1.2's
    `repr` contract — an un-isolated key's realm has to be identifiable in an `AlreadyProvided`
    message). A realm an entry isolates onto the string `"db"` therefore projects to the same
    slot here, which is the label-keyed projection's known limit and is why the `repr`, not
    this helper, is what tells two realms sharing a label apart.
    """
    wanted = frozenset(keys)
    return {
        (realm.label, impl.key.name): impl.value
        for realm, impl in runtime.store.items()
        if impl.key in wanted
    }


def equivalent(left: dict[tuple[str, str], Any], right: dict[tuple[str, str], Any], /) -> bool:
    """Two store projections up to each key's own `≃_k` (`Key.eq`, else `==`).

    Every key this file binds declares no `eq`, so `≃_k` is `==` for all of them; the function
    is written over the lookup rather than inlined because that is the comparison §4.3's
    properties are stated at and a later key with an `eq` would otherwise silently be compared
    too strictly.
    """
    if frozenset(left) != frozenset(right):
        return False
    return all(value == right[slot] for slot, value in left.items())


def entry_states(loader: Loader, *ids: str) -> dict[str, FiberState | None]:
    """Each named entry's lifecycle tag, or `None` for an entry declaring no fiber.

    Keyed by entry id rather than by component name: two entries routinely name one url (the
    two consumers of the reassignment tests), and uids are not comparable across the two
    runtimes an endpoint test builds, `revise` drawing a fresh one by construction.
    """
    found: dict[str, FiberState | None] = {}
    for entry_id in ids:
        fiber = loader.fiber_of(entry_id)
        found[entry_id] = None if fiber is None else fiber.state
    return found


def children_of(runtime: Runtime, parent: FiberLike, /) -> tuple[FiberLike, ...]:
    """The registered rows whose `π` is `parent` — the fibers it instantiated itself."""
    return tuple(row for row in runtime.rows() if row is not parent and row.parent.fiber is parent)


def settled(runtime: Runtime, /) -> bool:
    """Whether every row is at a settled tag with no transition handle left."""
    return all(
        row.inertia is None and row.state in (FiberState.INACTIVE, FiberState.ACTIVE)
        for row in runtime.rows()
    )


async def quiesce(runtime: Runtime, /, *, turns: int = 40) -> None:
    """`idle()` then `settle()` until nothing is in flight (§4.2 step 4), bounded."""
    async with asyncio.timeout(PATIENCE):
        for _ in range(turns):
            await runtime.idle()
            await runtime.settle()
            if settled(runtime):
                return
    raise AssertionError("the composition never reached a settled state")


async def load(configuration: Tree, resolver: FakeResolver, /) -> tuple[Runtime, Loader]:
    """`boot` the configuration and wait for it to quiesce."""
    booted = await boot(configuration, resolver=resolver)
    await quiesce(booted.runtime)
    return booted.runtime, booted.loader


async def reapply(runtime: Runtime, loader: Loader, configuration: Tree, /) -> None:
    """Reconcile to a new configuration and wait for it to quiesce."""
    async with asyncio.timeout(PATIENCE):
        await loader.apply(configuration)
    await quiesce(runtime)


def tag(fiber: FiberLike, /) -> FiberState:
    """A fiber's current tag, read through a call so an earlier assertion does not narrow it.

    `FiberLike.state` is a mutable attribute that Algorithm 5 rewrites, and mypy keeps what the
    first `assert fiber.state is …` narrowed it to across the awaits that follow, so a second
    one in the same test reads as a non-overlapping identity check. This is how a test says the
    tag moved.
    """
    return fiber.state


def row_of(loader: Loader, entry_id: str, /) -> Fiber:
    """The fiber an entry declares, asserted present — line 3362's binding, read forward."""
    found = loader.fiber_of(entry_id)
    assert found is not None, f"no fiber for entry {entry_id!r}"
    return found


# --- entries become fibers -----------------------------------------------------------------


async def test_entries_become_fibers(resolver: FakeResolver, ledger: Ledger) -> None:
    """One entry declares one fiber, and the loader holds the binding both ways (line 3362)."""
    provider = Spec(name="p", ledger=ledger, value="postgres")
    consumer = Spec(name="c", ledger=ledger)
    configuration = tree(
        Entry(id="p", url="toy:provide_db", config=provider),
        Entry(id="c", url="toy:consume_db", config=consumer),
    )
    runtime, loader = await load(configuration, resolver)

    assert entry_states(loader, "p", "c") == {"p": FiberState.ACTIVE, "c": FiberState.ACTIVE}
    assert consumer.seen["db"] == "postgres"
    assert bindings(runtime, (DB,)) == {("db", "db"): "postgres"}
    declared = loader.entry_of(row_of(loader, "p").uid)
    assert declared is not None
    assert declared.id == "p"
    assert loader.keys["db"] is DB


async def test_an_isolate_name_resolves_through_the_key_index(resolver: FakeResolver, ledger: Ledger) -> None:
    """`Loader.keys` is what `resolve_names` resolves against, and a typo is an `UnknownKey`."""
    configuration = tree(isolated("p", "toy:provide_db", Spec(name="p", ledger=ledger), {"bd": True}))
    with pytest.raises(UnknownKey) as raised:
        await load(configuration, resolver)
    assert "'bd'" in str(raised.value)


async def test_a_disabled_entry_declares_no_fiber(resolver: FakeResolver, ledger: Ledger) -> None:
    """`disabled` gives `τ` (line 3376), so a disabled entry is not instantiated at all.

    And removing it again is a legal edit with nothing to take out: an entry that was never
    enabled has no record, which is the one place a reconciliation may name an id this loader
    does not hold.
    """
    configuration = tree(
        Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger), disabled=True)
    )
    runtime, loader = await load(configuration, resolver)

    assert entry_states(loader, "p") == {"p": None}
    assert ledger.acquired["p"] == 0
    assert bindings(runtime, (DB,)) == {}

    await reapply(runtime, loader, tree())

    assert entry_states(loader, "p") == {"p": None}


# --- the two loader-side components --------------------------------------------------------


async def test_a_group_isolates_a_key_its_child_declares(resolver: FakeResolver, ledger: Ledger) -> None:
    """A group entry's own `isolate` may name a key only its **children** declare.

    That is the paper's own example of a group's annotation (lines 3424-3427 applied to a
    branch node), and it turns on two things at once: every component of a reconciliation
    round is loaded and indexed before any entry resolves a name — `resolve_names` is total
    over the names an entry gives, and the group's children are not loaded until its `apply`
    runs — and `ρ` is resolved through the parent chain, so the child's own frame inherits the
    group's realm for a key the child isolates nowhere (§1.4's sharing rule).
    """
    provider = Spec(name="p", ledger=ledger)
    children = (Entry(id="p", url="toy:provide_db", config=provider),)
    runtime, loader = await load(
        tree(
            Entry(
                id="g",
                url="cordis:group",
                isolate=frozendict({"db": "alpha"}),
                config=children,
            )
        ),
        resolver,
    )

    assert bindings(runtime, (DB,)) == {("alpha", "db"): "value"}
    assert row_of(loader, "p").ctx.realms(frozenset({DB}))[DB] is loader.realms["alpha"]


async def test_group_loads_children_and_retires_them(resolver: FakeResolver, ledger: Ledger) -> None:
    """`group` loads a child list as a subgroup, and retiring it cascades (line 3384)."""
    provider = Spec(name="p", ledger=ledger, value="pg")
    consumer = Spec(name="c", ledger=ledger)
    children = (
        Entry(id="p", url="toy:provide_db", config=provider),
        Entry(id="c", url="toy:consume_db", config=consumer),
    )
    runtime, loader = await load(tree(Entry(id="g", url="cordis:group", config=children)), resolver)

    assert consumer.seen["db"] == "pg"
    assert row_of(loader, "p").parent.fiber is row_of(loader, "g")
    assert ledger.live("p") == 1

    await reapply(runtime, loader, tree())

    assert entry_states(loader, "g", "p", "c") == {"g": None, "p": None, "c": None}
    assert ledger.balanced()
    assert bindings(runtime, (DB,)) == {}


async def test_reorder_is_inert(resolver: FakeResolver, ledger: Ledger) -> None:
    """Reordering a child list causes zero transitions (§5.2.1's keyed diff over child ids).

    `group`'s `update` hook re-enters `composition.reconcile_children`, which is keyed by id,
    so a reordered list with no field changed yields no change at all and the hook answers
    `True` — "I applied it" — with nothing to apply.
    """
    first = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    second = Entry(id="c", url="toy:consume_db", config=Spec(name="c", ledger=ledger))
    runtime, loader = await load(tree(Entry(id="g", url="cordis:group", config=(first, second))), resolver)
    before = {name: row_of(loader, name).uid for name in ("g", "p", "c")}
    loaded = dict(ledger.acquired)

    await reapply(runtime, loader, tree(Entry(id="g", url="cordis:group", config=(second, first))))

    assert {name: row_of(loader, name).uid for name in ("g", "p", "c")} == before
    assert dict(ledger.acquired) == loaded
    assert dict(ledger.released) == {}


async def test_group_gains_a_child_without_a_rebuild(resolver: FakeResolver, ledger: Ledger) -> None:
    """A child added to a group's list is one `ctx.use`, not a rebuild of the group.

    That is the incremental half of lines 3419-3422 the hook can apply synchronously: `ctx.use`
    is synchronous (only the transition it arms is a task), so the create arm of the keyed diff
    fits inside an `Update` hook. The remove arm does not, and `Loader._reconcile_group` says
    why at its own docstring.
    """
    provider = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    consumer = Spec(name="c", ledger=ledger)
    runtime, loader = await load(tree(Entry(id="g", url="cordis:group", config=(provider,))), resolver)
    before = row_of(loader, "g").uid

    await reapply(
        runtime,
        loader,
        tree(
            Entry(
                id="g",
                url="cordis:group",
                config=(provider, Entry(id="c", url="toy:consume_db", config=consumer)),
            )
        ),
    )

    assert row_of(loader, "g").uid == before  # the group itself was never reloaded
    assert ledger.acquired["p"] == 1  # nor was the child it already held
    assert consumer.seen["db"] == "value"
    assert row_of(loader, "c").parent.fiber is row_of(loader, "g")


async def test_group_losing_a_child_retires_that_child_alone(resolver: FakeResolver, ledger: Ledger) -> None:
    """A child **removed** from a group's list is retired where it stands (lines 3419-3422).

    Corollary 69: what the departing child installed is withdrawn and the fibers around it are
    left as they were. The round retracts the child before the group's `update` hook runs
    (§11.26), so the hook has nothing left to wait for.
    """
    provider = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    consumer = Spec(name="c", ledger=ledger)
    leaving = Entry(id="c", url="toy:consume_db", config=consumer)
    runtime, loader = await load(
        tree(Entry(id="g", url="cordis:group", config=(provider, leaving))), resolver
    )
    before = {name: row_of(loader, name).uid for name in ("g", "p")}

    await reapply(runtime, loader, tree(Entry(id="g", url="cordis:group", config=(provider,))))

    assert loader.fiber_of("c") is None
    assert ledger.live("c") == 0  # what the departing child installed was withdrawn
    assert row_of(loader, "p").state is FiberState.ACTIVE
    assert {name: row_of(loader, name).uid for name in ("g", "p")} == before
    assert ledger.acquired["p"] == 1
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}
    assert len(tuple(runtime.rows())) == 3  # the loader's service, the group, the sibling


async def test_include_grafts_a_subtree(resolver: FakeResolver, ledger: Ledger, tmp_path: Path) -> None:
    """`include` reads an external configuration and grafts its entries in (line 3385)."""
    provider = Spec(name="p", ledger=ledger, value="from-file")
    consumer = Spec(name="c", ledger=ledger)
    resolver.define("toy:provide_db", fixed(provide_db, provider))
    resolver.define("toy:consume_db", fixed(consume_db, consumer))
    external = tmp_path / "nested.json"
    external.write_text(
        format_tree(
            tree(
                Entry(id="p", url="toy:provide_db"),
                nested=tree(Entry(id="c", url="toy:consume_db")),
            )
        ),
        encoding="utf-8",
    )
    configuration = tree(Entry(id="i", url="cordis:include", config=IncludeConfig(path=external)))
    runtime, loader = await load(configuration, resolver)

    assert consumer.seen["db"] == "from-file"
    assert row_of(loader, "p").parent.fiber is row_of(loader, "i")
    assert row_of(loader, "c").parent.fiber is row_of(loader, "i")

    await reapply(runtime, loader, tree())

    assert ledger.balanced()
    assert bindings(runtime, (DB,)) == {}


async def test_include_takes_its_parser_by_injection(
    resolver: FakeResolver, ledger: Ledger, tmp_path: Path
) -> None:
    """§5.2.1 says "YAML or JSON"; cordis ships JSON and takes any other parser by injection."""
    provider = Spec(name="p", ledger=ledger, value="injected")
    resolver.define("toy:provide_db", fixed(provide_db, provider))
    external = tmp_path / "nested.toy"
    external.write_text("p=toy:provide_db\n", encoding="utf-8")

    def parse(text: str) -> Any:
        """A one-line stand-in for `yaml.safe_load`: `id=url` per line."""
        rows = [line.split("=", 1) for line in text.splitlines() if line]
        return {"entries": [{"id": name, "url": url} for name, url in rows], "children": {}}

    runtime, loader = await load(
        tree(Entry(id="i", url="cordis:include", config=IncludeConfig(path=external, parse=parse))),
        resolver,
    )

    assert bindings(runtime, (DB,)) == {("db", "db"): "injected"}
    assert row_of(loader, "p").parent.fiber is row_of(loader, "i")


async def test_an_injected_parser_may_return_what_json_cannot_serialize(
    resolver: FakeResolver, ledger: Ledger, tmp_path: Path
) -> None:
    """The injected parser's result reaches `composition.tree_from_data`, not `json.dumps`.

    `Entry.config` is `Any` (Definition 81) and a real parser for the format §5.2.1 names
    returns Python objects JSON has no spelling for — a `date` is YAML's own scalar. While
    `include` round-tripped the parsed data back through `json.dumps` to reach `parse_tree`
    (there being no "tree from already-parsed data" entry point), such a configuration failed
    with a `TypeError` from a serializer the host never asked for. This is the behaviour that
    round trip cost, asserted through the loader's own entry↔fiber binding.
    """
    provider = Spec(name="p", ledger=ledger, value="dated")
    resolver.define("toy:provide_db", fixed(provide_db, provider))
    external = tmp_path / "nested.toy"
    external.write_text("p=toy:provide_db\n", encoding="utf-8")
    payload = datetime.date(2026, 11, 18)

    def parse(text: str) -> Any:
        """`yaml.safe_load`'s shape, with YAML's own date scalar in the entry's config.

        The `{"kind": "json"}` envelope is the format's own (`composition._config_to_json`):
        `config` is typed `Any`, so the envelope is what tells a plain payload apart from a
        group's list of child entries, and an injected parser answers to the same reader.
        """
        rows = [line.split("=", 1) for line in text.splitlines() if line]
        config = {"kind": "json", "value": payload}
        return {"entries": [{"id": name, "url": url, "config": config} for name, url in rows]}

    with pytest.raises(TypeError):  # the round trip this replaced, shown to be the barrier
        json.dumps(parse(external.read_text(encoding="utf-8")))

    runtime, loader = await load(
        tree(Entry(id="i", url="cordis:include", config=IncludeConfig(path=external, parse=parse))),
        resolver,
    )

    declared = loader.entry_of(row_of(loader, "p").uid)
    assert declared is not None
    assert declared.config is payload  # the parser's own object, neither re-encoded nor refused
    assert bindings(runtime, (DB,)) == {("db", "db"): "dated"}


async def test_include_refuses_a_parsers_malformed_tree_with_the_readers_own_message(
    resolver: FakeResolver, ledger: Ledger, tmp_path: Path
) -> None:
    """One reader for both routes, so an injected parser gets `tree_from_data`'s field message."""
    external = tmp_path / "nested.toy"
    external.write_text("anything\n", encoding="utf-8")

    def parse(text: str) -> Any:
        return {"entries": {"p": "toy:provide_db"}}  # an object where a list belongs

    runtime, loader = await load(
        tree(Entry(id="i", url="cordis:include", config=IncludeConfig(path=external, parse=parse))),
        resolver,
    )

    outcome = row_of(loader, "i").outcome
    assert isinstance(outcome, ValueError)
    assert "'entries' must be a JSON list" in str(outcome)


async def test_include_reads_a_url(resolver: FakeResolver, ledger: Ledger, tmp_path: Path) -> None:
    """`IncludeConfig.url` is opened with `urllib.request` — stdlib, so no dependency.

    A `file://` url is what makes the branch testable without a network, and it is also the
    honest shape of the capability: the url is the host's own configuration reference, read
    once at load, and `include` is standard-library-only either way.
    """
    provider = Spec(name="p", ledger=ledger, value="by-url")
    resolver.define("toy:provide_db", fixed(provide_db, provider))
    external = tmp_path / "nested.json"
    external.write_text(format_tree(tree(Entry(id="p", url="toy:provide_db"))), encoding="utf-8")

    runtime, loader = await load(
        tree(Entry(id="i", url="cordis:include", config=IncludeConfig(url=external.as_uri()))),
        resolver,
    )

    assert bindings(runtime, (DB,)) == {("db", "db"): "by-url"}
    assert row_of(loader, "p").parent.fiber is row_of(loader, "i")


async def test_include_refuses_a_payload_naming_neither_source(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """Exactly one of `path`/`url` is set (§1.13), and the refusal is the fiber's own outcome.

    The refusal happens inside the `include` fiber's effect function, which is §4.4's Failure
    route: the error is recorded as the fiber's `outcome` beside an `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` state (R-G)
    rather than propagating to whoever called `apply`.
    """
    runtime, loader = await load(tree(Entry(id="i", url="cordis:include", config=IncludeConfig())), resolver)

    fiber = row_of(loader, "i")
    assert fiber.state is FiberState.INACTIVE
    assert isinstance(fiber.outcome, CordisError)
    assert "neither" in str(fiber.outcome)


# --- managed realms ------------------------------------------------------------------------


async def test_shared_realm_is_reclaimed(resolver: FakeResolver, ledger: Ledger) -> None:
    """A shared realm is released when the last entry naming it goes (lines 3430-3431).

    And its store slot is empty at release: `release_realm` asserts it and refuses otherwise,
    which is the half `realms_for` cannot implement — the provider's own deactivation is what
    empties the slot (Corollary 69), so a realm released with a binding still in it would
    strand that binding at an atom nothing can name again.
    """
    provider = isolated("p", "toy:provide_db", Spec(name="p", ledger=ledger), {"db": "alpha"})
    consumer = isolated("c", "toy:consume_db", Spec(name="c", ledger=ledger), {"db": "alpha"})
    runtime, loader = await load(tree(provider, consumer), resolver)
    alpha = loader.realms["alpha"]
    assert bindings(runtime, (DB,)) == {("alpha", "db"): "value"}

    await reapply(runtime, loader, tree(provider))

    assert loader.realms["alpha"] is alpha  # the provider still names it

    await reapply(runtime, loader, tree())

    assert "alpha" not in loader.realms
    assert alpha not in runtime.store  # empty at release, which is what the assertion is for
    assert bindings(runtime, (DB,)) == {}


async def test_release_refuses_a_realm_an_entry_still_names(resolver: FakeResolver, ledger: Ledger) -> None:
    """`release_realm` is the count reaching zero, not a way to drop a live realm."""
    provider = isolated("p", "toy:provide_db", Spec(name="p", ledger=ledger), {"db": "alpha"})
    runtime, loader = await load(tree(provider), resolver)

    with pytest.raises(CordisError) as raised:
        loader.release_realm("alpha")
    assert "still named by 1 entry" in str(raised.value)
    assert loader.realms["alpha"] is not None
    assert bindings(runtime, (DB,)) == {("alpha", "db"): "value"}


async def test_a_refused_release_leaves_no_realm_no_entry_names(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11.9: one refused release abandons neither the other names nor the refused one.

    Two entries pin `CACHE` at shared realms, and entry `a`'s `isolate` is edited onto the realm
    entry `b`'s binding occupies: `b` claims a realm of its own and pins its binding into
    `beta`, which the consumer `c` names, so O-Insert's premise admits the move (§11.26 refuses
    one onto a claimed pair). That is §11.3's recorded residual in its cross-entry shape: Line 12
    skips the move, the destination being filled, so `a`'s binding stays at `alpha` and the
    `realms` arm's release of the old names runs against an occupied slot. `release_realm`
    refuses — rightly, since dropping the atom would strand that binding at a realm nothing can
    name — and the refusal reaches the caller, which this asserts.

    What it also asserts is the bookkeeping either side of that refusal, which is what was
    wrong: the name-by-name loop released as it counted, so the names after the refusing one in
    an unordered `frozenset` were never counted out, and the refused name itself sat at a count
    of zero with nothing that would try again. Both are visible through `Loader.realms`, whose
    own docstring is "a realm is discarded once no entry names it" — and after the entries are
    gone, no realm is.
    """
    first = Spec(name="a", ledger=ledger, value="a-value")
    second = Spec(name="b", ledger=ledger, value="b-value")
    entry_a = isolated("a", "toy:pin_two", first, {"db": "a-db", "cache": "alpha"})
    entry_b = isolated("b", "toy:pin_two", second, {"db": "b-db", "cache": "b-own"})
    entry_c = isolated("c", "toy:consume_cache", Spec(name="c", ledger=ledger), {"cache": "beta"})
    runtime, loader = await load(tree(entry_a, entry_c), resolver)
    # `a`'s second episode pins the realm its first one installed `cache` at; `b` pins `beta`.
    first.seen["pin_cache"] = loader.realms["alpha"]
    second.seen["pin_cache"] = loader.realms["beta"]
    await reapply(runtime, loader, tree(entry_a, entry_b, entry_c))
    assert sorted(loader.realms) == ["a-db", "alpha", "b-db", "b-own", "beta"]

    moved = isolated("a", "toy:pin_two", first, {"db": "a-db", "cache": "beta"})
    with pytest.raises(CordisError) as raised:
        async with asyncio.timeout(PATIENCE):
            await loader.apply(tree(moved, entry_b, entry_c))
    assert "still holds the binding at 'cache'" in str(raised.value)
    await quiesce(runtime)

    await reapply(runtime, loader, tree())

    assert entry_states(loader, "a", "b") == {"a": None, "b": None}
    assert dict(loader.realms) == {}  # every name counted out, and the refused atom retried
    assert bindings(runtime, (DB, CACHE)) == {}
    assert ledger.live("a") == 0 and ledger.live("b") == 0


async def test_local_realm_travels(resolver: FakeResolver, ledger: Ledger) -> None:
    """`isolate: true` keeps its binding across a move between groups (lines 3427-3429).

    A local realm is "private to the entry and tagged by its id, which the entry carries with
    it wherever it moves", so the entry's realm after the move is tagged by the entry and not
    by whichever group now holds it, and no other entry can name it. **The atom is re-minted**,
    because §1.13 releases a local realm with its entry and the move is a removal and a
    creation; nothing can observe that, a local realm being private to one entry by
    construction, and the two assertions below are what *is* observable.

    The move is two reconciliations rather than one, which is `Loader.apply`'s
    removals-before-creations ruling read one level down: a single round would issue the new
    child's O-Insert against the old child's standing provision claim (Lemma 62(2)).
    """
    child = isolated("x", "toy:provide_db", Spec(name="x", ledger=ledger), {"db": True})
    other = isolated("y", "toy:provide_db", Spec(name="y", ledger=ledger), {"db": True})
    left = Entry(id="a", url="cordis:group", config=(child,))
    empty_left = Entry(id="a", url="cordis:group", config=())
    runtime, loader = await load(tree(left, Entry(id="b", url="cordis:group", config=()), other), resolver)
    held = row_of(loader, "x")
    slot = next(realm for realm, impl in runtime.store.items() if impl.fiber is held)
    assert slot.label == "x:db"
    assert {realm.label for realm in runtime.store} >= {"x:db", "y:db"}

    await reapply(runtime, loader, tree(empty_left, Entry(id="b", url="cordis:group", config=()), other))
    await reapply(
        runtime, loader, tree(empty_left, Entry(id="b", url="cordis:group", config=(child,)), other)
    )

    moved = row_of(loader, "x")
    carried = moved.ctx.realms(frozenset({DB}))[DB]
    assert moved.parent.fiber is row_of(loader, "b")  # it moved between the groups
    assert carried.label == slot.label == "x:db"  # tagged by the entry's id, not by its group
    assert bindings(runtime, (DB,))[("x:db", "db")] == "value"  # and the binding came with it
    # Privacy: the other entry's local realm is a different atom, so the two never share one.
    assert carried is not row_of(loader, "y").ctx.realms(frozenset({DB}))[DB]


# --- Algorithm 7 ---------------------------------------------------------------------------


async def test_delimiter_is_inherited_after_rewrite(resolver: FakeResolver, ledger: Ledger) -> None:
    """eq. 64: the frame's post-hoc writes reach a context derived from it **before** them.

    The fiber's own context is derived at Algorithm 4 Line 8, before any reassignment, so if
    the tables were copied at derivation rather than resolved through the parent chain, neither
    Line 6's tag nor Line 8's `ρ'` would be visible through it — `affected` would misclassify
    every existing descendant and a nested entry's realm would never move (§1.4, §2.7(3)).
    """
    provider = Spec(name="p", ledger=ledger)
    before = isolated("p", "toy:provide_db_with_child", provider, {"db": "alpha"})
    after = isolated("p", "toy:provide_db_with_child", provider, {"db": "beta"})
    runtime, loader = await load(tree(before), resolver)
    held = row_of(loader, "p").ctx  # derived before the rewrite
    assert held.tag(DB) is None
    assert held.realms(frozenset({DB}))[DB] is loader.realms["alpha"]

    await reapply(runtime, loader, tree(after))

    assert held is row_of(loader, "p").ctx  # the same fiber, the same context
    assert held.tag(DB) is not None
    assert held.realms(frozenset({DB}))[DB] is loader.realms["beta"]
    child = children_of(runtime, row_of(loader, "p"))[0]
    assert child.ctx.tag(DB) is held.tag(DB)  # inherited, which is what `own` reads
    assert child.ctx.realms(frozenset({DB}))[DB] is loader.realms["beta"]


async def test_patch_isolation_visibility(resolver: FakeResolver, ledger: Ledger) -> None:
    """`own`-agreeing dependents keep their visibility; `own`-separated ones flip (lines 3473-3477)."""
    provider = Spec(name="p", ledger=ledger, value="pg")
    stayer = Spec(name="stayer", ledger=ledger)
    gainer = Spec(name="gainer", ledger=ledger)
    at_alpha = isolated("p", "toy:provide_db_with_child", provider, {"db": "alpha"})
    at_beta = isolated("p", "toy:provide_db_with_child", provider, {"db": "beta"})
    left_behind = isolated("c", "toy:consume_db", stayer, {"db": "alpha"})
    ahead = isolated("d", "toy:consume_db", gainer, {"db": "beta"})
    runtime, loader = await load(tree(at_alpha, left_behind, ahead), resolver)

    assert stayer.seen["db"] == "pg"  # own-separated, and it can see the binding now
    assert "db" not in gainer.seen  # own-separated the other way: nothing at beta yet
    assert entry_states(loader, "c", "d") == {"c": FiberState.ACTIVE, "d": FiberState.INACTIVE}

    await reapply(runtime, loader, tree(at_beta, left_behind, ahead))

    assert bindings(runtime, (DB,)) == {("beta", "db"): "pg"}
    assert entry_states(loader, "c", "d") == {"c": FiberState.INACTIVE, "d": FiberState.ACTIVE}
    assert gainer.seen["db"] == "pg"
    # The own-agreeing dependent moved with the provider: it is inside the entry's δ_k scope,
    # so it reads the binding at the new realm exactly as it read it at the old one.
    child: Spec = provider.seen["child"]
    assert child.seen["db"] == "pg"
    assert children_of(runtime, row_of(loader, "p"))[0].state is FiberState.ACTIVE


async def test_one_round_per_reassignment(resolver: FakeResolver, ledger: Ledger) -> None:
    """One transition and one notification round per reassignment, however many keys moved.

    Two keys change realm at once, and the entry's component is loaded exactly twice over the
    whole history — once at the initial load and once for Line 9's single unload-then-reload
    (OD-12(a)). A per-key loop would show three acquires and two releases.

    The two keys go to two realms rather than one because the store is keyed by realm alone
    (Definition 24, §1.2b): two keys isolated to one realm share one slot, which is the
    mechanism and not a limitation.
    """
    provider = Spec(name="p", ledger=ledger)
    before = isolated("p", "toy:provide_two", provider, {"db": "alpha", "cache": "gamma"})
    after = isolated("p", "toy:provide_two", provider, {"db": "beta", "cache": "delta"})
    runtime, loader = await load(tree(before), resolver)
    assert ledger.acquired["p"] == 1

    await reapply(runtime, loader, tree(after))

    assert ledger.acquired["p"] == 2
    assert ledger.released["p"] == 1
    assert bindings(runtime, (DB, CACHE)) == {
        ("beta", "db"): "value",
        ("delta", "cache"): "cache:value",
    }
    assert "alpha" not in loader.realms
    assert "gamma" not in loader.realms


async def test_patch_isolation_equals_revision() -> None:
    """Algorithm 7 and the revision composite reach the same store from the same state.

    §2.7: the shorter route is licensed "at its endpoint" only (lines 2960-2964), and without
    this comparison nothing justifies it at all. Both runs start from the same configuration
    and reach the same reassigned one — one through `apply`'s `realms` dispatch (Algorithm 7),
    the other through `Loader.revise`, which is §4.4 Configuration's composite and the
    calculus's own answer for a fiber whose interface has changed (lines 2932-2935).
    """
    reached: list[tuple[dict[tuple[str, str], Any], dict[str, FiberState | None]]] = []
    for shortcut in (True, False):
        marks = Ledger()
        provider = Spec(name="p", ledger=marks)
        before = isolated("p", "toy:provide_db", provider, {"db": "alpha"})
        after = isolated("p", "toy:provide_db", provider, {"db": "beta"})
        left_behind = isolated("c", "toy:consume_db", Spec(name="c", ledger=marks), {"db": "alpha"})
        ahead = isolated("d", "toy:consume_db", Spec(name="d", ledger=marks), {"db": "beta"})
        runtime, loader = await load(tree(before, left_behind, ahead), FakeResolver(CATALOGUE))
        if shortcut:
            await reapply(runtime, loader, tree(after, left_behind, ahead))
        else:
            async with asyncio.timeout(PATIENCE):
                await loader.revise(after)
            await quiesce(runtime)
        reached.append((bindings(runtime, (DB,)), entry_states(loader, "p", "c", "d")))

    fast, reference = reached
    assert equivalent(fast[0], reference[0])
    assert fast[0] == {("beta", "db"): "value"}
    assert fast[1] == reference[1]
    assert fast[1] == {
        "p": FiberState.ACTIVE,
        "c": FiberState.INACTIVE,
        "d": FiberState.ACTIVE,
    }


async def test_patch_isolation_equals_revision_for_an_inherited_realm() -> None:
    """The same endpoint claim for a key the entry's **ancestor** isolates (Algorithm 7 Line 2).

    `test_patch_isolation_equals_revision` above has no nested case, and a top-level entry
    inherits nothing: its bare `isolate` overlay and the table its frame resolves coincide, so
    an unresolved ρ' is right there by accident. A group child is where they part. `g` and its
    child `p` both isolate `db` onto the shared realm `alpha`, so `p`'s frame resolves `db` to
    `alpha` through its *own* overlay and through its parent's alike — and dropping `p`'s own
    selector therefore moves nothing at all. Line 4's Δ is `∅`, which is §1.13(5)'s zero
    transitions and zero notifications.

    Handing Line 4 the bare overlay instead made `realm_of` answer `DB.own_realm` for the
    dropped key — a realm no context in this composition resolves — so Δ reported a move,
    Lines 10-14 spliced the live binding out of `alpha` into it, and Line 17 filtered the
    dependents against that wrong `s₂`: the provider stayed ACTIVE at an unreachable realm,
    the consumer went INACTIVE with `committed = None`, and the composition was quiet. Both
    endpoints are asserted, which is what §2.7(1) licenses the shortcut at.

    It calls `patch_isolation` directly because that is how the defect is reachable:
    `Loader.apply` sees a group child's `isolate` edit as the group's own `config` change and
    `reconcile_group` routes it through the whole group's `revise`. `patch_isolation` is a
    public member of the public `cordis.loader` and the one `composition.Change` names as the
    applier for `realms`, so a host driving a reassignment itself reaches it.
    """
    reached: list[tuple[dict[tuple[str, str], Any], dict[str, FiberState | None]]] = []
    for shortcut in (True, False):
        marks = Ledger()
        provider = Spec(name="p", ledger=marks)
        consumer = Spec(name="c", ledger=marks)
        before = isolated("p", "toy:provide_db", provider, {"db": "alpha"})
        after = isolated("p", "toy:provide_db", provider, {})
        children = (before, Entry(id="c", url="toy:consume_db", config=consumer))
        runtime, loader = await load(
            tree(
                Entry(
                    id="g",
                    url="cordis:group",
                    isolate=frozendict({"db": "alpha"}),
                    config=children,
                )
            ),
            FakeResolver(CATALOGUE),
        )
        assert bindings(runtime, (DB,)) == {("alpha", "db"): "value"}
        async with asyncio.timeout(PATIENCE):
            if shortcut:
                await loader.patch_isolation(after, frozendict())
            else:
                await loader.revise(after)
        await quiesce(runtime)
        reached.append((bindings(runtime, (DB,)), entry_states(loader, "g", "p", "c")))
        assert row_of(loader, "p").ctx.realms(frozenset({DB}))[DB] is loader.realms["alpha"]

    fast, reference = reached
    assert equivalent(fast[0], reference[0])
    assert fast[0] == {("alpha", "db"): "value"}
    assert fast[1] == reference[1]
    assert fast[1] == {
        "g": FiberState.ACTIVE,
        "p": FiberState.ACTIVE,
        "c": FiberState.ACTIVE,
    }


async def test_splice_moves_the_binding_and_skips_a_filled_destination(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """**Algorithm 7 Lines 10-14**, the shell transaction, with a non-empty batch.

    Everything about this loop was previously unexecuted — `plan_splice` is covered by the
    composition suite, but the read-modify-write it feeds only ever ran on an empty tuple, so
    the one rule the method exists for was unverified: "skip a move whose destination an
    earlier splice of the same batch filled, which is Line 12's `not store[s₂]` read against
    the store the splice is building". `plan_splice` tested every move against the *pre*-splice
    store and cannot see it.

    Reaching a non-empty batch takes the one provider shape the loop is computed for — one that
    pins its realms and so does **not** reinstall at `ρ'` (`pin_two`'s docstring says why
    nothing else does). Two keys are then reassigned onto **one** shared realm, which is what
    makes the two moves collide at a single destination (`Store` is keyed by realm alone).

    What is asserted is Line 12 exactly as printed, not a nicer rule: in `patch.diff`'s order
    (key-name order, so `cache` first) the first move lands and the **second is skipped**,
    leaving `db` where it was rather than clobbering `cache`. A loop that applied both moves
    sequentially against the pre-splice store would lose one binding outright.

    `patch_isolation` is called directly, as `test_patch_isolation_equals_revision_for_an_
    inherited_realm` does: routed through `Loader.apply`, the `realms` arm releases the old
    shared names afterwards and `release_realm` refuses while `alpha` still holds the binding
    this test's whole point is that it keeps.
    """
    spec = Spec(name="p", ledger=ledger)
    before = isolated("p", "toy:pin_two", spec, {"db": "alpha", "cache": "delta"})
    runtime, loader = await load(tree(before), resolver)

    assert bindings(runtime, (DB, CACHE)) == {
        ("alpha", "db"): "value",
        ("delta", "cache"): "cache:value",
    }
    # The second episode pins both keys where the first one installed them.
    spec.seen["pin_db"] = loader.realms["alpha"]
    spec.seen["pin_cache"] = loader.realms["delta"]

    gamma = Realm("gamma")  # one realm for both keys: the two moves share a destination
    async with asyncio.timeout(PATIENCE):
        await loader.patch_isolation(
            isolated("p", "toy:pin_two", spec, {"db": "gamma", "cache": "gamma"}),
            frozendict({DB: gamma, CACHE: gamma}),
        )
    await quiesce(runtime)

    # The provider reinstalled at `alpha`/`delta` (it pinned them), so Line 10 found both old
    # slots occupied and `gamma` free. `cache` moves; `db`'s move is then skipped because the
    # splice being built already holds `gamma`.
    assert bindings(runtime, (DB, CACHE)) == {
        ("gamma", "cache"): "cache:value",
        ("alpha", "db"): "value",
    }
    assert runtime.store[gamma].key is CACHE
    assert loader.realms["alpha"] in runtime.store
    assert row_of(loader, "p").state is FiberState.ACTIVE
    assert ledger.live("p") == 1


async def _spliced(resolver: FakeResolver, ledger: Ledger, /) -> tuple[Runtime, Loader, Spec, Realm]:
    """One provider whose `CACHE` binding Algorithm 7 Lines 13-14 have actually **moved**.

    The two tests below both need the endpoint the reassignment tests stop at, so the setup is
    written once: `pin_two` pins the realm its first episode installed at, so Line 9's
    unload-then-reload puts the binding back at `delta` while `ρ'` says `gamma`, and Line 12's
    premise holds — which is the only shape in the port that reaches the splice loop with work
    to do (`pin_two`'s own docstring says why nothing else does).
    """
    spec = Spec(name="p", ledger=ledger)
    runtime, loader = await load(tree(isolated("p", "toy:pin_two", spec, {"cache": "delta"})), resolver)
    spec.seen["pin_cache"] = loader.realms["delta"]
    gamma = Realm("gamma")

    async with asyncio.timeout(PATIENCE):
        await loader.patch_isolation(
            isolated("p", "toy:pin_two", spec, {"cache": "gamma"}), frozendict({CACHE: gamma})
        )
    await quiesce(runtime)
    assert runtime.store[gamma].key is CACHE, "nothing was spliced; the test's premise is gone"
    return runtime, loader, spec, gamma


async def test_a_spliced_binding_is_withdrawn_at_the_slot_it_moved_to(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: Corollary 69 holds for a binding Algorithm 7 Lines 13-14 moved.

    The reassignment tests above stop at the endpoint of the *reassignment*. This drives the
    **teardown after** it, which is where the splice was unsound: `Context.set`'s inverse
    withdrew the realm captured at install (`delta`) while the splice had re-keyed the `Impl`
    to `gamma`, so the provider reached INACTIVE with its accumulator run and empty and its
    binding still in the store. Corollary 69 was false; O-Remove's `dom(σ_n) = ∅` premise could
    never come to hold again, so `runtime.remove` and `Loader.revise` — §4.4 Configuration's
    composite, and failure's **only** exit — refused that entry for ever.

    `coeffects.installed_at` follows the install rather than the realm symbol, which is a
    refinement of OD-4(a) ("remove what I installed") and not a move to OD-4(b): it answers the
    captured realm whenever nothing moved the install.
    """
    runtime, loader, spec, gamma = await _spliced(resolver, ledger)
    provider = row_of(loader, "p")

    provider.retire()
    await quiesce(runtime)

    assert provider.state is FiberState.INACTIVE
    assert ledger.live("p") == 0
    assert gamma not in runtime.store  # Corollary 69: a departing fiber contributes nothing
    assert bindings(runtime, (CACHE,)) == {}
    # And failure's only exit is available again, which is what the stranded slot had closed.
    async with asyncio.timeout(PATIENCE):
        await loader.revise(isolated("p", "toy:pin_two", spec, {"cache": "gamma"}))
    await quiesce(runtime)
    fresh = row_of(loader, "p")
    assert fresh is not provider
    assert fresh.state is FiberState.ACTIVE


async def test_a_dependent_of_a_spliced_binding_is_notified_when_it_goes(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: the withdrawal notifies at the realm the binding was **reachable** at.

    The other half of the same divergence. A dependent of a spliced binding resolves `s₂`,
    because that is where the binding sits; `Context.set`'s inverse notified through the issuing
    context, which for a pinned install still resolves `s₁`, so Algorithm 3 Line 5's realm test
    refreshed none of them. The dependent stayed ACTIVE with `ω` naming a retired, INACTIVE
    provider whose inverses had already run — Theorem 70(2) false — while `Inspection.quiet()`
    reported the composition settled. This is `decisions.binding_test` at the withdrawn slot,
    the same reading §10.1 already took for Algorithm 5 Lines 19 and 25.
    """
    runtime, loader, _spec, gamma = await _spliced(resolver, ledger)
    # Instantiated on a context that resolves `CACHE` where the binding now sits, rather than
    # through a second entry: `patch_isolation` was driven directly here (as every reassignment
    # test drives it), so the applied tree still names `delta` and a reconciliation round would
    # try to release a realm this provider has pinned itself back into.
    seen = Spec(name="r", ledger=ledger)
    reader = runtime.root.isolate(CACHE, gamma).use(consume_cache, seen)
    await quiesce(runtime)
    assert tag(reader) is FiberState.ACTIVE
    assert seen.seen["cache"] == "cache:value"

    row_of(loader, "p").retire()
    await quiesce(runtime)

    assert tag(reader) is FiberState.INACTIVE
    assert ledger.live("r") == 0
    # Theorem 70's third clause: the dependent read the binding in its own teardown, so it was
    # deactivated as a dependent of the provision rather than left holding a dangling `ω`.
    assert seen.seen["at_release"] == "cache:value"
    assert reader.target is NoTarget


async def test_a_reassigned_provider_waits_for_the_old_realms_dependents(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """Theorem 70(2) across Algorithm 7: Line 8 writes `ρ'` before Line 9's transition, so Line
    25's realm test no longer selects the dependents of the old realm. They still rely on the
    provider, so its inverses wait for theirs."""
    provider = Spec(name="p", ledger=ledger)
    watched = Spec(name="c", ledger=ledger)
    before = isolated("p", "toy:provide_db", provider, {"db": "alpha"})
    after = isolated("p", "toy:provide_db", provider, {"db": "beta"})
    consumer = isolated("c", "toy:witness_db", watched, {"db": "alpha"})
    runtime, loader = await load(tree(before, consumer), resolver)

    await reapply(runtime, loader, tree(after, consumer))

    assert watched.seen["provider_live_at_release"] == 1
    assert row_of(loader, "c").state is FiberState.INACTIVE


async def test_a_spliced_bindings_provider_waits_for_its_dependents(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """Theorem 70(2)-(3) for a binding Algorithm 7 Lines 13-14 moved: the dependent resolves the
    new slot, the provider's context still resolves the old one, and the provider's inverses
    must wait for the dependent's all the same."""
    runtime, loader, _spec, gamma = await _spliced(resolver, ledger)
    gate = asyncio.Event()
    log: list[str] = []

    @component(inject=(CACHE,))
    async def leaving(ctx: Any, _: None) -> AsyncIterator[Inverse]:
        async def release() -> None:
            log.append("begin")
            async with asyncio.timeout(PATIENCE):
                await gate.wait()
            log.append("end")

        yield release

    runtime.root.isolate(CACHE, gamma).use(leaving)
    await quiesce(runtime)
    provider = row_of(loader, "p")

    provider.retire()
    async with asyncio.timeout(PATIENCE):
        while "begin" not in log:
            await asyncio.sleep(0)
    for _ in range(TURNS):
        await asyncio.sleep(0)

    assert tag(provider) is FiberState.UNLOADING
    assert ledger.live("p") == 1  # its own inverse has not run under the dependent

    gate.set()
    await quiesce(runtime)

    assert tag(provider) is FiberState.INACTIVE
    assert ledger.live("p") == 0


async def test_splice_against_a_transition_in_flight(resolver: FakeResolver, ledger: Ledger) -> None:
    """A reload in flight across a reassignment diverts, and the move waits for it (§2.7, OD-17).

    The dependent is LOADING, so it is installed with a committed view naming the provider, and
    Line 9's transition may not revert the provider under it (Theorem 70): `apply` returns only
    once the dependent's step has landed and it has unloaded. The claim asserted is also that
    it never *lands* against a store it never targeted — it does not reach ACTIVE holding a
    committed view of a provider that has moved — and that its ledger still balances.

    Line 8 writes `ρ'` before Line 9's transition, so Line 25's realm test does not select the
    old-realm dependent; what holds the provider is the committed view (`decisions.relied`).
    """
    gate = asyncio.Event()
    provider = Spec(name="p", ledger=ledger)
    blocked = Spec(name="slow", ledger=ledger, gate=gate)
    before = isolated("p", "toy:provide_db", provider, {"db": "alpha"})
    after = isolated("p", "toy:provide_db", provider, {"db": "beta"})
    consumer = isolated("c", "toy:slow_consume_db", blocked, {"db": "alpha"})
    runtime, loader = await load(tree(before), resolver)

    async with asyncio.timeout(PATIENCE):
        await loader.apply(tree(before, consumer))
        for _ in range(TURNS):  # let the consumer's load reach its gate
            await asyncio.sleep(0)
    assert row_of(loader, "c").state is FiberState.LOADING
    assert blocked.seen["db"] == "value"

    moving = asyncio.create_task(loader.apply(tree(after, consumer)))
    for _ in range(TURNS):
        await asyncio.sleep(0)

    # The provider has left service and reverts nothing while the dependent's load is in flight,
    # and that load is already diverted.
    assert not moving.done()
    assert row_of(loader, "p").state is FiberState.UNLOADING
    assert bindings(runtime, (DB,)) == {("alpha", "db"): "value"}
    assert ledger.live("p") == 1
    assert row_of(loader, "c").state is FiberState.LOADING
    assert row_of(loader, "c").target is NoTarget

    gate.set()
    async with asyncio.timeout(PATIENCE):
        await moving
    await quiesce(runtime)

    assert bindings(runtime, (DB,)) == {("beta", "db"): "value"}
    assert row_of(loader, "c").state is FiberState.INACTIVE
    # It never landed against the moved store and was never re-entered against it either: one
    # acquire for the whole history, the gated load it was already in. `committed is None` is
    # *not* the assertion to make here — Algorithm 5 Line 28 discards the committed view on
    # every exit from `unload`, so it holds of any settled fiber and would hold of an
    # implementation that had let this one reach ACTIVE and then torn it down again.
    assert ledger.acquired["slow"] == 1
    assert ledger.live("slow") == 0  # and what it installed on the way was withdrawn


# --- the remaining four `Change` members ---------------------------------------------------


async def test_metadata_is_in_place(resolver: FakeResolver, ledger: Ledger) -> None:
    """`intercept` is updated in place: no transition, no notify (line 3415).

    The new metadata is read through a context derived **before** the change, which is what
    makes "updated in place" true of a running composition.
    """
    reader = Spec(name="r", ledger=ledger)
    provider = Entry(id="p", url="toy:provide_tagged", config=Spec(name="p", ledger=ledger, value="v"))
    plain = Entry(id="r", url="toy:read_tagged", config=reader)
    tagged = Entry(id="r", url="toy:read_tagged", intercept=frozendict({"tagged": "!"}), config=reader)
    runtime, loader = await load(tree(provider, plain), resolver)
    fiber = row_of(loader, "r")
    uid, loads = fiber.uid, ledger.acquired["r"]
    derived = reader.seen["ctx"]
    assert reader.seen["tagged"] == "v"
    assert derived[TAGGED] == "v"

    await reapply(runtime, loader, tree(provider, tagged))

    assert derived[TAGGED] == "v!"  # the ancestor's write, through a context derived before it
    assert row_of(loader, "r") is fiber  # no revision
    assert fiber.uid == uid
    assert ledger.acquired["r"] == loads  # no transition: the component never ran again
    assert ledger.released["r"] == 0


async def test_a_childs_intercept_merges_with_its_groups(resolver: FakeResolver, ledger: Ledger) -> None:
    """Definition 27: `ι[k ↦ ι(k) ⊕_k ν]` onto what is inherited, so a nested entry cannot shed
    its group's restriction by declaring one of its own. It holds after the group's is updated
    in place (line 3415), through the child's context and one derived from it."""
    reader = Spec(name="r", ledger=ledger)
    provider = Entry(id="p", url="toy:provide_guarded", config=Spec(name="p", ledger=ledger, value="v"))
    children = (
        Entry(id="r", url="toy:read_guarded", intercept=frozendict({"guarded": ("child",)}), config=reader),
    )

    def grouped(rule: str) -> Entry:
        return Entry(id="g", url="cordis:group", intercept=frozendict({"guarded": (rule,)}), config=children)

    runtime, loader = await load(tree(provider, grouped("group")), resolver)
    assert reader.seen["ctx"][GUARDED] == "v['child', 'group']"
    assert reader.seen["derived"][GUARDED] == "v['child', 'group', 'mine']"

    await reapply(runtime, loader, tree(provider, grouped("tighter")))

    assert ledger.acquired["r"] == 1  # in place: nothing was reloaded
    assert reader.seen["ctx"][GUARDED] == "v['child', 'tighter']"
    assert reader.seen["derived"][GUARDED] == "v['child', 'mine', 'tighter']"


async def test_config_update_endpoint_equals_revision(resolver: FakeResolver, ledger: Ledger) -> None:
    """A `config` change reaches one endpoint by three routes (lines 3417-3418).

    A component declaring `update` and answering `True` ("I applied it") is **not reloaded** —
    its uid is unchanged and its effect function never runs again. One answering `False`, and
    one declaring no hook at all, both fall back to `revise`, §4.4 Configuration's composite.
    All three end where a from-scratch load of the new payload would.
    """
    applied = Spec(name="applied", ledger=ledger, value="old")
    material = Spec(name="material", ledger=ledger, value="old", accept=False)
    plain = Spec(name="plain", ledger=ledger, value="old")
    runtime, loader = await load(
        tree(
            Entry(id="a", url="toy:tracked", config=applied),
            Entry(id="m", url="toy:tracked", config=material),
            Entry(id="n", url="toy:untracked", config=plain),
        ),
        resolver,
    )
    uids = {name: row_of(loader, name).uid for name in ("a", "m", "n")}

    await reapply(
        runtime,
        loader,
        tree(
            Entry(id="a", url="toy:tracked", config=replace(applied, value="new")),
            Entry(id="m", url="toy:tracked", config=replace(material, value="new")),
            Entry(id="n", url="toy:untracked", config=replace(plain, value="new")),
        ),
    )

    assert row_of(loader, "a").uid == uids["a"]  # the hook applied it: no reload
    assert ledger.acquired["applied"] == 1
    assert row_of(loader, "m").uid != uids["m"]  # a material change is a revision
    assert ledger.acquired["material"] == 2
    assert row_of(loader, "n").uid != uids["n"]  # and so is no hook at all
    assert ledger.acquired["plain"] == 2
    assert {spec.name: spec.seen["live"] for spec in (applied, material, plain)} == {
        "applied": "new",
        "material": "new",
        "plain": "new",
    }

    # The endpoint, against a from-scratch load of the new configuration (Theorem 80).
    fresh = Ledger()
    scratch = [
        Spec(name="applied", ledger=fresh, value="new"),
        Spec(name="material", ledger=fresh, value="new", accept=False),
        Spec(name="plain", ledger=fresh, value="new"),
    ]
    scratch_runtime, scratch_loader = await load(
        tree(
            Entry(id="a", url="toy:tracked", config=scratch[0]),
            Entry(id="m", url="toy:tracked", config=scratch[1]),
            Entry(id="n", url="toy:untracked", config=scratch[2]),
        ),
        FakeResolver(CATALOGUE),
    )

    # These two components bind nothing, so the endpoint compared is the live payload and the
    # lifecycle tags, not the store — a store comparison here would be `{} == {}` and would
    # hold of a broken implementation too.
    assert entry_states(scratch_loader, "a", "m", "n") == entry_states(loader, "a", "m", "n")
    assert {spec.name: spec.seen["live"] for spec in scratch} == {
        "applied": "new",
        "material": "new",
        "plain": "new",
    }
    assert bindings(scratch_runtime, (DB,)) == bindings(runtime, (DB,)) == {}


async def test_disable_then_enable(resolver: FakeResolver, ledger: Ledger) -> None:
    """`disable` is an O-Retire; `enable` is a revision with a **fresh** fiber (line 3423)."""
    provider = Spec(name="p", ledger=ledger)
    running = Entry(id="p", url="toy:provide_db", config=provider)
    stopped = Entry(id="p", url="toy:provide_db", config=provider, disabled=True)
    runtime, loader = await load(tree(running), resolver)
    first = row_of(loader, "p")

    await reapply(runtime, loader, tree(stopped))

    assert first.retired is True
    assert first.state is FiberState.INACTIVE
    assert bindings(runtime, (DB,)) == {}
    assert ledger.live("p") == 0

    await reapply(runtime, loader, tree(running))

    second = row_of(loader, "p")
    assert second is not first
    assert second.uid != first.uid  # never an un-retire (lines 2955-2957)
    assert second.retired is False
    assert second.state is FiberState.ACTIVE
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}
    assert ledger.acquired["p"] == 2


async def test_a_changed_url_rebuilds_the_entry(resolver: FakeResolver, ledger: Ledger) -> None:
    """`id`/`url` → `rebuild`, "since its identity or its component has changed" (line 3413).

    `rebuild` is `revise`, the one member of `Change` whose answer is the whole composite: the
    entry keeps its id — Definition 81's "stable identifier … the identity that survives
    revision" — while everything the url selected is replaced, `d` and `p` included.
    """
    provider = Spec(name="p", ledger=ledger)
    before = Entry(id="p", url="toy:provide_db", config=provider)
    after = Entry(id="p", url="toy:provide_db_with_child", config=provider)
    runtime, loader = await load(tree(before), resolver)
    first = row_of(loader, "p")
    assert children_of(runtime, first) == ()

    await reapply(runtime, loader, tree(after))

    second = row_of(loader, "p")
    assert second.uid != first.uid
    assert second.name == "provide_db_with_child"
    assert not any(row is first for row in runtime.rows())
    assert len(children_of(runtime, second)) == 1  # the new component's own child
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}


# --- the revision composite ----------------------------------------------------------------


async def test_revise_reinserts_at_the_same_keys(resolver: FakeResolver, ledger: Ledger) -> None:
    """Lemma 62(2): a retired, un-removed row's provision claim blocks an O-Insert at its keys.

    Which is why `revise` removes before it reinserts, and why `Runtime.remove` exists at all.
    The first half of this test is the failure the removal step prevents, asserted rather than
    described: a hand-retired row still claims `DB`, so a second claimant is refused.
    """
    entry = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    runtime, loader = await load(tree(entry), resolver)
    first = row_of(loader, "p")
    first.retire()
    async with asyncio.timeout(PATIENCE):
        await first
    await quiesce(runtime)
    assert bindings(runtime, (DB,)) == {}  # the binding is gone, the claim is not

    with pytest.raises(CordisError):
        runtime.root.use(provide_db, Spec(name="intruder", ledger=ledger))

    async with asyncio.timeout(PATIENCE):
        await loader.revise(entry)
    await quiesce(runtime)

    second = row_of(loader, "p")
    assert second.uid != first.uid
    assert second.provide == frozenset({DB})
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}
    assert not any(row is first for row in runtime.rows())  # O-Remove dropped it


async def test_revision_endpoint(resolver: FakeResolver, ledger: Ledger) -> None:
    """§4.4 Configuration: the revision composite's endpoint equals a from-scratch load."""
    provider = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    consumer = Entry(id="c", url="toy:consume_db", config=Spec(name="c", ledger=ledger))
    runtime, loader = await load(tree(provider, consumer), resolver)
    before = row_of(loader, "p").uid

    async with asyncio.timeout(PATIENCE):
        await loader.revise(provider)
    await quiesce(runtime)

    fresh = Ledger()
    scratch_runtime, scratch_loader = await load(
        tree(
            Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=fresh)),
            Entry(id="c", url="toy:consume_db", config=Spec(name="c", ledger=fresh)),
        ),
        FakeResolver(CATALOGUE),
    )

    assert row_of(loader, "p").uid != before  # a fresh fiber, the entry being the identity
    assert equivalent(bindings(runtime, (DB,)), bindings(scratch_runtime, (DB,)))
    assert entry_states(loader, "p", "c") == entry_states(scratch_loader, "p", "c")
    assert ledger.balanced() is False  # the revised fiber's second load is still standing
    assert ledger.live("p") == 1


# --- the file half of the configuration record ---------------------------------------------


def test_read_tree_round_trips(tmp_path: Path) -> None:
    """`read_tree` is the file half of `composition.parse_tree`."""
    configuration = tree(
        Entry(id="p", url="toy:provide_db", isolate=frozendict({"db": "alpha"})),
        nested=tree(Entry(id="q", url="toy:consume_db")),
    )
    path = tmp_path / "cordis.json"
    path.write_text(format_tree(configuration), encoding="utf-8")

    assert read_tree(path) == configuration
    assert json.loads(path.read_text(encoding="utf-8"))["entries"][0]["id"] == "p"


async def test_boot_returns_the_runtime_and_its_loader(resolver: FakeResolver, ledger: Ledger) -> None:
    """`boot` brings a runtime up from a configuration and hands back both halves."""
    booted = await boot(
        tree(Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))),
        resolver=resolver,
    )
    await quiesce(booted.runtime)

    assert isinstance(booted.runtime, Runtime)
    assert isinstance(booted.loader, Loader)
    assert bindings(booted.runtime, (DB,)) == {("db", "db"): "value"}
    assert booted.loader.fiber_of("p") is not None


# --- the five-way dispatch's edges -------------------------------------------------------


async def test_a_rebuild_that_also_disables_leaves_no_fiber(resolver: FakeResolver, ledger: Ledger) -> None:
    """One edit that repoints a `url` **and** sets `disabled` ends at the retirement.

    `composition.reconcile_entry` short-circuits an `id`/`url` change to `("rebuild",)` alone
    (paper line 3413), so the `disabled` field never reaches the dispatch as a change of its
    own and `revise` is the only member that sees this edit. The composite's second half is
    "reinsert *the entry*", and a disabled entry declares no fiber (line 3423), so there is
    nothing to reinsert: `revise` stops after the retirement rather than refusing the entry it
    was handed.
    """
    spec = Spec(name="p", ledger=ledger)
    before = Entry(id="p", url="toy:provide_db", config=spec)
    after = Entry(id="p", url="toy:provide_db_with_child", config=spec, disabled=True)
    runtime, loader = await load(tree(before), resolver)
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}

    await reapply(runtime, loader, tree(after))

    assert loader.fiber_of("p") is None
    assert bindings(runtime, (DB,)) == {}
    assert ledger.live("p") == 0

    # And it is still an entry the configuration can bring up again, by the one named member.
    await reapply(runtime, loader, tree(replace(after, disabled=False)))

    assert row_of(loader, "p").name == "provide_db_with_child"
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}


async def test_a_rebuild_that_also_enables_brings_the_entry_up(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: the mirror of the test above, and the reason `_dispatch`'s no-record arm is total.

    `reconcile_entry` short-circuits a `url` change to `("rebuild",)` **alone** (paper line
    3413), so an edit that both repoints the url of a *born-disabled* entry and clears its flag
    reaches `_dispatch` with no `"enable"` in `changes` at all — and that entry has no record,
    because line 3423 skips a disabled entry at creation. A no-record arm that branched on
    `changes` therefore returned in silence for the one edit that was asking the entry to come
    up: no member of the dispatch ran, nothing was logged, and `Inspection.quiet()` was `True`.
    `enable` is called for **any** non-disabled recordless entry instead, being the one member
    total over both shapes a recordless entry can be in.
    """
    spec = Spec(name="p", ledger=ledger)
    born_off = Entry(id="p", url="toy:provide_db", config=spec, disabled=True)
    runtime, loader = await load(tree(born_off), resolver)
    assert loader.fiber_of("p") is None

    # One edit, two fields: the url is repointed and the flag cleared. `changes` is ("rebuild",).
    await reapply(runtime, loader, tree(Entry(id="p", url="toy:provide_db_with_child", config=spec)))

    assert row_of(loader, "p").name == "provide_db_with_child"
    assert tag(row_of(loader, "p")) is FiberState.ACTIVE
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}
    assert ledger.live("p") == 1


async def test_enable_brings_up_an_entry_born_disabled(resolver: FakeResolver, ledger: Ledger) -> None:
    """`enable` on an entry that was never instantiated is an instantiation, not a revision.

    A `disabled` entry is skipped at creation (line 3423), so an entry born disabled holds no
    record at all and `revise`'s first step — the retirement of a fiber — has nothing to act
    on. §1.11's dispatch gives the `enable` change exactly one named `Loader` member, so both
    spellings of "clear the flag" answer to this one: it is called directly here, which is the
    route `Loader.apply` cannot cover for a host driving the member itself.
    """
    spec = Spec(name="p", ledger=ledger)
    stopped = Entry(id="p", url="toy:provide_db", config=spec)
    runtime, loader = await load(tree(replace(stopped, disabled=True)), resolver)
    assert loader.fiber_of("p") is None

    async with asyncio.timeout(PATIENCE):
        await loader.enable(stopped)
    await quiesce(runtime)

    assert row_of(loader, "p").state is FiberState.ACTIVE
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}
    assert ledger.acquired["p"] == 1


async def test_a_config_update_on_an_inactive_entry_is_a_revision(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """A component's `update` hook is consulted only on an ACTIVE fiber (§4.4, line 2912).

    "Apply this payload in place" presupposes an episode to apply it to. A failed entry has
    none: its `committed` is `None`, so a hook reading a declared key off `fiber.ctx` — which
    `group`'s own does, for the `Loader` it is handed — raises `InactiveAccess` out of
    Algorithm 6 instead of answering `True` or `False`. §4.4 makes the revision composite
    failure's **only** exit, so the loader takes it and the raise never reaches `apply`.

    The group here fails on purpose: paper line 3419 fixes a group entry's config as its list
    of child entries, and this one is a string, which is the `CordisError` a hand-written
    configuration file earns. Repairing the config is then the ordinary `config` change.
    """
    runtime, loader = await load(tree(Entry(id="g", url="cordis:group", config="not-entries")), resolver)
    failed = row_of(loader, "g")
    assert failed.state is FiberState.INACTIVE
    assert isinstance(failed.outcome, CordisError)

    child = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    await reapply(runtime, loader, tree(Entry(id="g", url="cordis:group", config=(child,))))

    repaired = row_of(loader, "g")
    assert repaired.uid != failed.uid  # the revision composite, with a fresh fiber
    assert repaired.state is FiberState.ACTIVE
    assert repaired.outcome is None
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}


async def test_an_isolate_edit_that_moves_no_key_is_inert(resolver: FakeResolver, ledger: Ledger) -> None:
    """`Δ = ∅` is zero transitions and zero notifications, not an unload-then-reload.

    Algorithm 7 Lines 6-14 are a loop over `Δ = {k | ρ(k) ≠ ρ'(k)}` and Line 18 notifies `Δ`,
    so an `isolate` edit whose `ρ'` equals `ρ` selects nothing at all. It is a reachable edit
    rather than a hypothetical one: `isolate` is per key with three selectors (OD-8) and only
    two of them name a realm, so `{"db": false}` → `{}` is a `realms` change by
    `reconcile_entry`'s field comparison and no change by Algorithm 7's own `Δ`. The same
    ruling as `test_reorder_is_inert` one level up.
    """
    spec = Spec(name="p", ledger=ledger)
    before = isolated("p", "toy:provide_db", spec, {"db": False})
    after = Entry(id="p", url="toy:provide_db", config=spec)
    runtime, loader = await load(tree(before), resolver)
    uid = row_of(loader, "p").uid

    await reapply(runtime, loader, tree(after))

    assert row_of(loader, "p").uid == uid
    assert ledger.acquired["p"] == 1
    assert dict(ledger.released) == {}
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}


async def test_a_surviving_local_realm_keeps_its_atom(resolver: FakeResolver, ledger: Ledger) -> None:
    """A local realm the new `isolate` still names is **not** released with the old table.

    A shared realm is reference-counted, so a reassignment can hand `_release_realms` the whole
    old set and claim-before-release leaves a surviving name where it was. A local realm has no
    count — it is keyed by `(entry.id, key)` and private to that entry — so releasing it is an
    unconditional drop, and dropping the slot the record's own `ρ` still points at makes the
    *next* reassignment mint a second atom for the same `(entry, key)`: `Δ` then reports a move
    between two atoms nothing moved between and the entry is unloaded and reloaded for it.

    Three rounds are the minimum that shows it — the first establishes the atom, the second
    reassigns something else while `db` stays local, the third is the reassignment that would
    read the dropped slot.
    """
    spec = Spec(name="p", ledger=ledger)
    both = isolated("p", "toy:provide_two", spec, {"db": True, "cache": "alpha"})
    db_only = isolated("p", "toy:provide_two", spec, {"db": True})
    moved = isolated("p", "toy:provide_two", spec, {"db": True, "cache": "beta"})
    runtime, loader = await load(tree(both), resolver)
    private = row_of(loader, "p").ctx.realms(frozenset({DB}))[DB]
    assert private.label == "p:db"

    await reapply(runtime, loader, tree(db_only))
    assert row_of(loader, "p").ctx.realms(frozenset({DB}))[DB] is private

    await reapply(runtime, loader, tree(moved))

    assert row_of(loader, "p").ctx.realms(frozenset({DB}))[DB] is private
    assert bindings(runtime, (DB, CACHE)) == {
        ("p:db", "db"): "value",
        ("beta", "cache"): "cache:value",
    }


async def test_a_childs_isolate_change_rebuilds_that_child(resolver: FakeResolver, ledger: Ledger) -> None:
    """A group child's `realms` change rebuilds that child, not its group.

    Algorithm 7 awaits a transition at Line 9 and a `group`'s hook is synchronous, so the child
    takes §4.4's composite: retracted ahead of the hook and instantiated again by it. The
    endpoint is what Theorem 80 fixes: the child's binding ends at the realm the surviving
    chain resolves, which with its own `isolate` gone is the group's.
    """
    spec = Spec(name="p", ledger=ledger)
    at_beta = isolated("p", "toy:provide_db", spec, {"db": "beta"})
    inherited = Entry(id="p", url="toy:provide_db", config=spec)

    def grouped(child: Entry, /) -> Tree:
        return tree(Entry(id="g", url="cordis:group", isolate=frozendict({"db": "alpha"}), config=(child,)))

    runtime, loader = await load(grouped(at_beta), resolver)
    assert bindings(runtime, (DB,)) == {("beta", "db"): "value"}
    before = {name: row_of(loader, name).uid for name in ("g", "p")}

    await reapply(runtime, loader, grouped(inherited))

    assert bindings(runtime, (DB,)) == {("alpha", "db"): "value"}
    assert row_of(loader, "g").uid == before["g"]
    assert row_of(loader, "p").uid != before["p"]
    assert row_of(loader, "p").ctx.realms(frozenset({DB}))[DB] is loader.realms["alpha"]
    assert "beta" not in loader.realms  # and the realm nobody names is gone


async def test_a_survivor_of_a_half_done_create_round_is_reconcilable(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: the applied-tree record is advanced against what a round **did**.

    `apply` is not transactional (§5.2.1 claims only Theorem 80's endpoint), and §1.13 used to
    record the consequence of a mid-round raise as the benign "the next round re-diffs from the
    previous tree". It was not benign. Here the round's first entry is created and its second
    raises `UnknownKey`, so a survivor exists that the previous tree does not name: every later
    round diffed it as a *creation* and `_instantiate` refused it as a duplicate id, while
    `apply` of a tree naming nothing issued nothing — the diff being empty — and **returned**,
    leaving that fiber ACTIVE with the configuration naming it nowhere. That returning round is
    Theorem 80's endpoint falsified: the call completed, and a from-scratch load of the tree it
    named would hold no fiber. `boot` reaches it too, and raises without returning a `Booted`,
    so the wedged loader and its live fiber are unreachable through boot's own return value.

    Both directions are asserted, because the wedge closed both: the corrective tree that keeps
    the survivor, and the empty tree that takes it out.
    """
    runtime, loader = await load(tree(), resolver)
    good = Entry(id="a", url="toy:tracked", config=Spec(name="a", ledger=ledger))
    broken = isolated("b", "toy:tracked", Spec(name="b", ledger=ledger), {"nosuchkey": True})

    with pytest.raises(UnknownKey):
        await loader.apply(tree(good, broken))
    await quiesce(runtime)
    survivor = row_of(loader, "a")
    assert survivor.state is FiberState.ACTIVE
    assert loader.fiber_of("b") is None

    # The corrective tree: the survivor is diffed as unchanged, not as a duplicate creation.
    await reapply(runtime, loader, tree(good))
    assert row_of(loader, "a") is survivor
    assert survivor.state is FiberState.ACTIVE
    assert ledger.live("a") == 1

    # And the configuration that names nothing really empties the composition.
    await reapply(runtime, loader, tree())
    assert loader.fiber_of("a") is None
    assert ledger.live("a") == 0
    assert tuple(runtime.rows()) == ()


async def test_an_entry_a_round_never_created_is_not_recorded_as_applied(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: `applied_after` records the entries the round *brought up*, not the ones it named.

    The sharp case for computing the record against reality rather than against the plan: the
    round that fixes the reason an entry refused names that entry **unchanged**. Recording the
    plan — even recording it in a `finally`, which is what makes the two rounds above
    recoverable — makes `reconcile_entry` answer with no changes at all for it, so no member of
    the dispatch is called and the entry is never instantiated: the configuration says it is
    loaded and the loader holds no fiber for it, for ever, with the composition quiet. Recorded
    against reality it is diffed as the creation it still is.

    `b` isolates a key no loaded component declares, so `resolve_names` refuses it (§1.11) while
    `a` comes up beside it; the next round adds the component that declares `spare`, leaving
    `b`'s own entry untouched. Every creation of a round is indexed before any of them resolves
    a name, so `b` resolves against `c`'s key even though `c` is written after it.
    """
    spare: Key[str, Any] = Key("spare")
    resolver.define("toy:spare_provider", replace(tracked, provide=frozenset({spare})))
    standing = Entry(id="a", url="toy:tracked", config=Spec(name="a", ledger=ledger))
    refused = isolated("b", "toy:tracked", Spec(name="b", ledger=ledger), {"spare": True})
    declarer = Entry(id="c", url="toy:spare_provider", config=Spec(name="c", ledger=ledger))
    runtime, loader = await load(tree(), resolver)

    with pytest.raises(UnknownKey):
        await loader.apply(tree(standing, refused))
    await quiesce(runtime)
    assert row_of(loader, "a").state is FiberState.ACTIVE
    assert loader.fiber_of("b") is None

    # The same `b`, unchanged, in a tree that now carries the component declaring its key.
    await reapply(runtime, loader, tree(standing, refused, declarer))

    assert row_of(loader, "b").state is FiberState.ACTIVE
    assert ledger.live("b") == 1
    assert entry_states(loader, "a", "b", "c") == {
        "a": FiberState.ACTIVE,
        "b": FiberState.ACTIVE,
        "c": FiberState.ACTIVE,
    }


async def test_an_entry_whose_revision_raised_comes_back_on_a_later_round(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: a record the revision composite dropped is re-diffed as a creation, not an update.

    The canonical HMR/config-edit failure: a `url` change whose `Resolver.load` raises.
    `Loader.revise` is `_retract` then `_instantiate` with no rollback, so the record is gone
    while the applied tree still named the entry — and `_dispatch`'s "held already but no
    record" branch then returned in silence for every later round whose `changes` did not
    happen to contain `enable`. The entry never came back: `fiber_of` stayed `None`,
    `Inspection.quiet()` was `True`, and no fiber carried an outcome. Two halves fix it, and
    both are exercised here — the applied tree stops naming an entry it does not hold, so the
    next round diffs a creation; and the no-record branch now calls `enable` whatever the
    round's changes are, `enable` being total over both shapes a recordless entry can be in.
    """
    spec = Spec(name="b", ledger=ledger)
    standing = Entry(id="a", url="toy:tracked", config=Spec(name="a", ledger=ledger))
    live = Entry(id="b", url="toy:tracked", config=spec)
    runtime, loader = await load(tree(standing, live), resolver)
    assert ledger.live("b") == 1

    with pytest.raises(KeyError):
        await loader.apply(tree(standing, replace(live, url="toy:not-registered")))
    await quiesce(runtime)
    assert loader.fiber_of("b") is None  # the retraction ran; the re-instantiation did not
    assert ledger.live("b") == 0
    assert row_of(loader, "a").state is FiberState.ACTIVE  # the sibling is untouched

    await reapply(runtime, loader, tree(standing, live))

    revived = row_of(loader, "b")
    assert revived.state is FiberState.ACTIVE
    assert ledger.live("b") == 1
    assert loader.entry_of(revived.uid) == live  # line 3362's binding, both ways again


async def test_one_round_repairs_a_record_a_direct_revise_dropped(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: `apply` takes its diff against reality, so **one** round repairs the composition.

    §5.2.1's per-field members are public and a host calls them directly — `apply_config` falls
    back to `revise`, HMR's entry swap is a `revise`, and `enable` is how an operator retries an
    entry that lost a `(key, realm)` race. Each is `_retract` then `_instantiate` with no
    rollback, so one that raises drops a record with no reconciliation round to re-record it.
    Writing the record against reality only at the *end* of a round leaves the next round
    diffing that entry as unchanged — no member of the dispatch is called — and it is the round
    after that brings it back; the same reconciliation at the top of `apply` makes it one.
    """
    live = Entry(id="a", url="toy:tracked", config=Spec(name="a", ledger=ledger))
    runtime, loader = await load(tree(live), resolver)
    assert ledger.live("a") == 1

    with pytest.raises(KeyError):
        await loader.revise(replace(live, url="toy:not-registered"))
    await quiesce(runtime)
    assert loader.fiber_of("a") is None
    assert ledger.live("a") == 0

    # The configuration has not changed at all, and one round is what brings the entry back.
    await reapply(runtime, loader, tree(live))

    assert tag(row_of(loader, "a")) is FiberState.ACTIVE
    assert ledger.live("a") == 1


async def test_a_round_that_loses_an_entry_to_a_collision_says_so_on_that_entry(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11: a `(key, realm)` collision *within one round* is reported on the losing entry.

    §1.10a checks O-Insert's disjointness eagerly in `Context.use` so that "the conflict
    reaches the caller"; `apply` issues a round's creations concurrently, so for two entries of
    one round both eager checks read a registry the winner's armed callback has not inserted
    into yet, and the refusal happens inside the loser's callback. `Context.effect`'s `on_raise`
    charges that to the **arming** fiber — the root marker here — whose `divert(⊥)` is a no-op
    and which `Inspection` does not project, so the loser used to be INACTIVE with
    `outcome=None` and the error existed nowhere a host could read. `fiber_of` now answers a
    fiber that carries it.

    What this does **not** claim, and §11 says so too: the round still returns successfully,
    `Inspection.quiet()` is still `True` and `idle()` still reports no failure, because the
    loser holds no registry row. Awaiting the issued insert inside `_create` would report it at
    `apply`, and that is refused — paper line 3399 makes a reconciliation complete once its
    instantiations are *issued*.
    """
    runtime, loader = await load(
        tree(
            Entry(id="a", url="toy:provide_db", config=Spec(name="a", ledger=ledger, value="A")),
            Entry(id="b", url="toy:provide_db", config=Spec(name="b", ledger=ledger, value="B")),
        ),
        resolver,
    )

    rows = frozenset(row.uid for row in runtime.rows())
    won = [name for name in ("a", "b") if row_of(loader, name).uid in rows]
    lost = [name for name in ("a", "b") if row_of(loader, name).uid not in rows]
    assert len(won) == 1 and len(lost) == 1, "exactly one entry may hold the one (key, realm)"

    winner, loser = row_of(loader, won[0]), row_of(loader, lost[0])
    assert winner.state is FiberState.ACTIVE
    assert loser.state is FiberState.INACTIVE
    conflict = loser.outcome
    assert isinstance(conflict, ProvisionConflict)
    assert conflict.key is DB
    assert conflict.claimant is loser
    assert conflict.holder is winner
    assert f"#{winner.uid}" in str(conflict)


# --- a round a cancellation interrupts (§11.8) ---------------------------------------------


async def test_a_cancelled_rebuild_round_is_retried_by_the_next_apply(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11.8: a cancelled round records what it **did**, so the same tree repairs it.

    A host bounds a reconciliation with `asyncio.timeout`, and that cancellation lands at one of
    the composite's own awaits — here `_retract`'s `await fiber`, inside the `revise` a `config`
    edit falls back to. The round has then retired the entry and not replaced it, and the record
    was advanced by **id presence**: the id is held before and after any update, so the new
    configuration was recorded as applied although nothing applied it, and `apply` of the
    identical tree diffed nothing and returned having issued nothing — the entry and its
    consumer INACTIVE for good with `quiet()` `True`, `settle()` returning and `idle()`
    re-raising nothing. Recording the value each record was *realized* with is what makes the
    retry diff the edit again.

    The cancelled round is not rolled back and this does not claim it is (§7.1(d), §11.4): what
    is claimed is that the endpoint stays reachable through `apply`, which is §11.4's own
    promise. The loop here is bounded by a turn count, not a timeout, because the state waited
    for is a gate nothing will open until the test does.
    """
    gate = asyncio.Event()
    provider = Spec(name="p", ledger=ledger, value="first", gate=gate)
    consumer = Spec(name="c", ledger=ledger)
    before = Entry(id="p", url="toy:slow_release_db", config=provider)
    reader = Entry(id="c", url="toy:consume_db", config=consumer)
    runtime, loader = await load(tree(before, reader), resolver)
    assert consumer.seen["db"] == "first"

    edited = Spec(name="p", ledger=ledger, value="second", gate=gate)
    rebuilt = tree(Entry(id="p", url="toy:slow_release_db", config=edited), reader)
    round_one = asyncio.ensure_future(loader.apply(rebuilt))
    for _ in range(TURNS):  # until the retraction is waiting on the gated inverse
        await asyncio.sleep(0)
        if tag(row_of(loader, "p")) is FiberState.UNLOADING:
            break
    assert tag(row_of(loader, "p")) is FiberState.UNLOADING
    round_one.cancel()
    with pytest.raises(asyncio.CancelledError):
        await round_one

    gate.set()  # the interrupted recovery finishes; nothing re-instantiates the entry
    await quiesce(runtime)
    assert entry_states(loader, "p", "c") == {"p": FiberState.INACTIVE, "c": FiberState.INACTIVE}
    assert Inspection(runtime).quiet()  # every health signal calls this settled

    await reapply(runtime, loader, rebuilt)  # the **identical** tree

    assert entry_states(loader, "p", "c") == {"p": FiberState.ACTIVE, "c": FiberState.ACTIVE}
    assert consumer.seen["db"] == "second"
    assert bindings(runtime, (DB,)) == {("db", "db"): "second"}
    assert ledger.live("p") == 1 and ledger.live("c") == 1


async def test_a_config_hook_that_raised_is_retried_by_the_next_round(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11.8: the record carries the payload the `update` hook **applied**, not the one it was
    handed.

    `apply_config` wrote the record's entry before calling the hook, so a hook that raises left
    the round reporting a failure while the record said the edit had been applied — and because
    `applied_after` records what each record holds, every later round diffed the identical tree
    as unchanged and the edit was lost for good. The hook here raises once and applies after
    that, so the repair is visible as the payload reaching the live component on the second
    round. `loader.entry_of` is the public reading of the record's entry, which is what the two
    assertions on the configuration go through.
    """
    spec = Spec(name="a", ledger=ledger, value="first")
    live = Entry(id="a", url="toy:touchy", config=spec)
    runtime, loader = await load(tree(live), resolver)
    uid = row_of(loader, "a").uid
    assert spec.seen["live"] == "first"

    edited = Spec(name="a", ledger=ledger, value="second")
    with pytest.raises(CordisError) as raised:
        async with asyncio.timeout(PATIENCE):
            await loader.apply(tree(Entry(id="a", url="toy:touchy", config=edited)))
    assert "cannot read this payload" in str(raised.value)
    await quiesce(runtime)

    declared = loader.entry_of(uid)
    assert declared is not None
    assert declared.config is spec  # the record did not claim a payload the hook refused
    assert spec.seen["live"] == "first"

    await reapply(runtime, loader, tree(Entry(id="a", url="toy:touchy", config=edited)))

    applied = loader.entry_of(uid)
    assert applied is not None
    assert applied.config is edited
    assert edited.seen["live"] == "second"  # the same edit, applied in place by the hook
    assert tag(row_of(loader, "a")) is FiberState.ACTIVE  # in place: no revision, same fiber
    assert row_of(loader, "a").uid == uid


async def test_a_cancelled_reassignment_does_not_record_the_isolate_it_never_applied(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11.8: Algorithm 7's shell writes the record's entry at Line 18, not at its first line.

    The record's entry is what `applied_after` reads, so writing the new `isolate` at the top of
    `patch_isolation` recorded a reassignment as applied however little of it had happened. The
    round cancelled here is the one `test_a_cancelled_reassignment_still_issues_its_reload`
    drives; this asserts the other half of its state, through `entry_of` — the public reading of
    line 3362's binding in the direction the loader records.
    """
    gate = asyncio.Event()
    provider = Spec(name="p", ledger=ledger, gate=gate)
    before = isolated("p", "toy:slow_release_db", provider, {"db": "alpha"})
    after = isolated("p", "toy:slow_release_db", provider, {"db": "beta"})
    runtime, loader = await load(tree(before), resolver)
    uid = row_of(loader, "p").uid

    round_one = asyncio.ensure_future(loader.apply(tree(after)))
    for _ in range(TURNS):
        await asyncio.sleep(0)
        if tag(row_of(loader, "p")) is FiberState.UNLOADING:
            break
    assert tag(row_of(loader, "p")) is FiberState.UNLOADING
    round_one.cancel()
    with pytest.raises(asyncio.CancelledError):
        await round_one
    gate.set()
    await quiesce(runtime)

    declared = loader.entry_of(uid)
    assert declared is not None
    assert declared.isolate == frozendict({"db": "alpha"})  # the value the record was realized at

    # And a round that completes records the new one, so the clean case is unchanged.
    await reapply(runtime, loader, tree(isolated("p", "toy:slow_release_db", provider, {"db": "gamma"})))
    moved = loader.entry_of(row_of(loader, "p").uid)
    assert moved is not None
    assert moved.isolate == frozendict({"db": "gamma"})


async def test_a_cancelled_reassignment_still_issues_its_reload(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """§11.8: Algorithm 7 Line 9's reload is issued even where its unload is interrupted.

    Line 9 is `divert(⊥)` then the two awaits that carry the unload and the rows it
    drops, and only then the `refresh` that brings the fiber back. A cancellation at either await
    left the entry diverted to ⊥ with **nothing able to move it**: a provider declares no key, so
    no notification reaches it; ⊥ was both its target and its recorded target, so every later
    `refresh` answered `"none"`; and Line 8 had already written `ρ'`, so the configuration said
    the reassignment was applied. `refresh` is synchronous and the runtime owns the transition it
    spawns, so issuing it in a `finally` is enough to bring the entry back against that `ρ'` with
    no further round at all — which is what this asserts, the apply task having been cancelled
    and never retried.
    """
    gate = asyncio.Event()
    provider = Spec(name="p", ledger=ledger, gate=gate)
    consumer = Spec(name="c", ledger=ledger)
    before = isolated("p", "toy:slow_release_db", provider, {"db": "alpha"})
    after = isolated("p", "toy:slow_release_db", provider, {"db": "beta"})
    reader = isolated("c", "toy:consume_db", consumer, {"db": "beta"})
    runtime, loader = await load(tree(before, reader), resolver)
    assert bindings(runtime, (DB,)) == {("alpha", "db"): "value"}
    assert tag(row_of(loader, "c")) is FiberState.INACTIVE  # it reads `beta`, which is empty

    round_one = asyncio.ensure_future(loader.apply(tree(after, reader)))
    for _ in range(TURNS):  # until Line 9's unload is waiting on the gated inverse
        await asyncio.sleep(0)
        if tag(row_of(loader, "p")) is FiberState.UNLOADING:
            break
    assert tag(row_of(loader, "p")) is FiberState.UNLOADING
    round_one.cancel()
    with pytest.raises(asyncio.CancelledError):
        await round_one

    gate.set()
    await quiesce(runtime)

    # No second round: the reload the cancellation interrupted was already issued.
    assert tag(row_of(loader, "p")) is FiberState.ACTIVE
    assert bindings(runtime, (DB,)) == {("beta", "db"): "value"}
    assert tag(row_of(loader, "c")) is FiberState.ACTIVE
    assert consumer.seen["db"] == "value"
    assert ledger.live("p") == 1


# --- reconciliation (§11.26) ---------------------------------------------------------------
# Theorem 80: the endpoint of a round is the endpoint of a load of its tree from scratch.


def grouped(entry_id: str, /, *children: Entry) -> Entry:
    """A group entry over `children`."""
    return Entry(id=entry_id, url="cordis:group", config=children)


def provider(entry_id: str, ledger: Ledger, /, url: str = "toy:provide_db", **fields: Any) -> Entry:
    """A provider of `DB` whose value is its entry id."""
    return Entry(id=entry_id, url=url, config=Spec(name=entry_id, ledger=ledger, value=entry_id), **fields)


def standing(loader: Loader, runtime: Runtime, /, *ids: str) -> tuple[object, ...]:
    """What a round left: the named entries' states, the bindings and the number of rows."""
    return (entry_states(loader, *ids), bindings(runtime, (DB, CACHE)), len(tuple(runtime.rows())))


@pytest.mark.parametrize("second", ["empty", "other", "same"])
async def test_overlapping_rounds_are_serialized(resolver: FakeResolver, ledger: Ledger, second: str) -> None:
    """Two `apply` calls at once end where one after the other would."""
    start = tree(provider("a", ledger), Entry("c", "toy:consume_db", config=Spec("c", ledger)))
    one = tree(provider("n", ledger), Entry("c", "toy:consume_db", config=Spec("c2", ledger)))
    last = {"empty": tree(), "other": tree(provider("m", ledger)), "same": start}[second]
    runtime, loader = await load(start, resolver)

    async with asyncio.timeout(PATIENCE):
        await asyncio.gather(loader.apply(one), loader.apply(last))
    await quiesce(runtime)

    fresh_runtime, fresh = await load(last, FakeResolver(CATALOGUE))
    ids = ("a", "c", "n", "m")
    assert standing(loader, runtime, *ids) == standing(fresh, fresh_runtime, *ids)


async def _reaches(before: Tree, after: Tree, ids: tuple[str, ...], resolver: FakeResolver) -> None:
    """One `apply` of `after` over `before` raises nothing and ends where a load of `after` does."""
    runtime, loader = await load(before, resolver)

    await reapply(runtime, loader, after)

    fresh_runtime, fresh = await load(after, FakeResolver(CATALOGUE))
    assert standing(loader, runtime, *ids) == standing(fresh, fresh_runtime, *ids)


async def test_a_claim_a_rebuild_frees_is_free_for_the_same_round(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """The provider moves to a new id while the old entry is repointed at something else."""
    reader = Entry("c", "toy:consume_db", config=Spec("c", ledger))
    await _reaches(
        tree(provider("a", ledger), reader),
        tree(provider("a", ledger, "toy:consume_cache"), provider("b", ledger), reader),
        ("a", "b", "c"),
        resolver,
    )


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ((("g", "a"), ("h",)), (("g",), ("h", "a"))),  # between groups
        ((("g", "a"),), (("g",), "a")),  # group to none
        (("a", ("g",)), (("g", "a"),)),  # none to group
    ],
)
async def test_an_entry_moves_between_groups_in_one_round(
    resolver: FakeResolver, ledger: Ledger, before: tuple[Any, ...], after: tuple[Any, ...]
) -> None:
    """A move is one round, raises nothing, and the next round leaves it where it is."""

    def built(shape: tuple[Any, ...]) -> Tree:
        return tree(
            *(
                provider(item, ledger)
                if isinstance(item, str)
                else grouped(item[0], *(provider(child, ledger) for child in item[1:]))
                for item in shape
            )
        )

    runtime, loader = await load(built(before), resolver)
    for _ in range(2):  # the second round: a child must not read as a removed top-level entry
        await reapply(runtime, loader, built(after))
        assert row_of(loader, "a").state is FiberState.ACTIVE
        assert bindings(runtime, (DB,)) == {("db", "db"): "a"}


async def test_a_round_leaves_a_group_child_revised_by_hand(resolver: FakeResolver, ledger: Ledger) -> None:
    """A round whose tree did not change takes nothing down, whatever a direct member did."""
    configured = tree(grouped("g", provider("a", ledger)))
    runtime, loader = await load(configured, resolver)
    async with asyncio.timeout(PATIENCE):
        await loader.revise(provider("a", ledger, "toy:provide_db_with_child"))
    await quiesce(runtime)

    await reapply(runtime, loader, configured)

    assert row_of(loader, "a").state is FiberState.ACTIVE


@pytest.mark.parametrize("claims", ["url", "isolate"])
async def test_a_group_child_edit_frees_its_claim_for_the_same_round(
    resolver: FakeResolver, ledger: Ledger, claims: str
) -> None:
    """A child repointed or reassigned stops claiming before the round creates its successor."""
    reader = Entry("c", "toy:consume_db", config=Spec("c", ledger))
    child = provider("a", ledger)
    edited = (
        provider("a", ledger, "toy:consume_cache")
        if claims == "url"
        else replace(child, isolate=frozendict({"db": "away"}))
    )
    await _reaches(
        tree(grouped("g", child), reader),
        tree(grouped("g", edited), provider("b", ledger), reader),
        ("a", "b", "c", "g"),
        resolver,
    )


async def test_a_group_child_rebuilt_frees_its_claim_for_a_top_level_entry(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """A group's removed provider and its top-level replacement, in one round."""
    reader = Entry("c", "toy:consume_db", config=Spec("c", ledger))
    await _reaches(
        tree(grouped("g", provider("a", ledger)), reader),
        tree(grouped("g"), provider("b", ledger), reader),
        ("a", "b", "c", "g"),
        resolver,
    )


async def test_disabling_a_provider_lets_a_replacement_in(resolver: FakeResolver, ledger: Ledger) -> None:
    """A disabled entry declares no fiber, so it claims nothing: in one round or a later one."""
    reader = Entry("c", "toy:consume_db", config=Spec("c", ledger))
    off = provider("a", ledger, disabled=True)
    await _reaches(
        tree(provider("a", ledger), reader),
        tree(off, provider("b", ledger), reader),
        ("a", "b", "c"),
        resolver,
    )
    runtime, loader = await load(tree(provider("a", ledger), reader), resolver)
    await reapply(runtime, loader, tree(off, reader))
    await reapply(runtime, loader, tree(off, provider("b", ledger), reader))
    assert row_of(loader, "c").state is FiberState.ACTIVE
    assert bindings(runtime, (DB,)) == {("db", "db"): "b"}


async def test_an_entry_disabled_directly_releases_its_claim_at_the_next_round(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """`Loader.disable` keeps the retired row; the round whose tree disables it drops it."""
    off = provider("a", ledger, disabled=True)
    runtime, loader = await load(tree(provider("a", ledger)), resolver)
    async with asyncio.timeout(PATIENCE):
        await loader.disable(off)

    await reapply(runtime, loader, tree(off, provider("b", ledger)))

    assert row_of(loader, "b").state is FiberState.ACTIVE


async def test_one_edit_may_change_config_and_disable(resolver: FakeResolver, ledger: Ledger) -> None:
    """The entry ends disabled, and is not run with the new payload on the way."""
    await _reaches(
        tree(provider("a", ledger)),
        tree(Entry("a", "toy:provide_db", config=Spec("a2", ledger), disabled=True)),
        ("a",),
        resolver,
    )
    assert ledger.acquired["a2"] == 0


@pytest.mark.parametrize("edit", ["url", "disabled", "isolate", "config", "removed"])
async def test_a_group_child_edit_leaves_its_siblings_running(
    resolver: FakeResolver, ledger: Ledger, edit: str
) -> None:
    """Lines 3419-3422: each child is updated by the same per-field dispatch as any entry."""
    sibling = provider("p", ledger)
    child = Entry("c", "toy:consume_db", config=Spec("c", ledger))
    edited = {
        "url": [replace(child, url="toy:witness_db")],
        "disabled": [replace(child, disabled=True)],
        "isolate": [replace(child, isolate=frozendict({"db": "away"}))],
        "config": [replace(child, config=Spec("c2", ledger))],
        "removed": [],
    }[edit]
    before = tree(grouped("g", sibling, child))
    after = tree(grouped("g", sibling, *edited))
    runtime, loader = await load(before, resolver)
    uids = {name: row_of(loader, name).uid for name in ("g", "p")}

    await reapply(runtime, loader, after)

    assert {name: row_of(loader, name).uid for name in ("g", "p")} == uids
    assert ledger.acquired["p"] == 1
    fresh_runtime, fresh = await load(after, FakeResolver(CATALOGUE))
    ids = ("g", "p", "c")
    assert standing(loader, runtime, *ids) == standing(fresh, fresh_runtime, *ids)


async def test_a_group_child_that_cannot_be_instantiated_in_place_can_be_reverted(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """An edit whose child names no such key ends as a load of it would, and reverting it
    restores the child the round had already retracted."""
    sibling = provider("p", ledger)
    child = Entry("c", "toy:consume_db", config=Spec("c", ledger))
    before = tree(grouped("g", sibling, child))
    after = tree(grouped("g", sibling, replace(child, isolate=frozendict({"nope": True}))))
    runtime, loader = await load(before, resolver)

    await reapply(runtime, loader, after)

    fresh_runtime, fresh = await load(after, FakeResolver(CATALOGUE))
    ids = ("g", "p", "c")
    assert standing(loader, runtime, *ids) == standing(fresh, fresh_runtime, *ids)

    await reapply(runtime, loader, before)

    again_runtime, again = await load(before, FakeResolver(CATALOGUE))
    assert standing(loader, runtime, *ids) == standing(again, again_runtime, *ids)


async def test_a_group_childs_config_is_handed_to_its_update_hook(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """The dispatch's `config` arm, one level down: applied in place, with no reload."""
    spec = Spec("c", ledger, value="one")
    child = Entry("c", "toy:tracked", config=spec)
    runtime, loader = await load(tree(grouped("g", child)), resolver)
    uids = {name: row_of(loader, name).uid for name in ("g", "c")}
    changed = replace(spec, value="two")

    await reapply(runtime, loader, tree(grouped("g", replace(child, config=changed))))

    assert {name: row_of(loader, name).uid for name in ("g", "c")} == uids
    assert changed.seen["live"] == "two"
    assert ledger.acquired["c"] == 1


async def test_a_group_childs_declining_hook_still_reloads_it(resolver: FakeResolver, ledger: Ledger) -> None:
    """A hook that answers `False` cannot be awaited from the group's, so the group is rebuilt."""
    spec = Spec("c", ledger, value="one")
    child = Entry("c", "toy:tracked", config=spec)
    runtime, loader = await load(tree(grouped("g", child)), resolver)
    changed = replace(spec, value="two", accept=False)

    await reapply(runtime, loader, tree(grouped("g", replace(child, config=changed))))

    assert changed.seen["live"] == "two"
    assert ledger.live("c") == 1


async def test_a_nested_group_loses_a_child_without_a_rebuild(resolver: FakeResolver, ledger: Ledger) -> None:
    """Group reconciliation and entry update recurse together down the tree (line 3422)."""
    sibling = provider("p", ledger)
    leaving = Entry("c", "toy:consume_db", config=Spec("c", ledger))
    runtime, loader = await load(tree(grouped("g", grouped("h", sibling, leaving))), resolver)
    uids = {name: row_of(loader, name).uid for name in ("g", "h", "p")}

    await reapply(runtime, loader, tree(grouped("g", grouped("h", sibling))))

    assert loader.fiber_of("c") is None
    assert ledger.live("c") == 0
    assert {name: row_of(loader, name).uid for name in ("g", "h", "p")} == uids
    assert ledger.acquired["p"] == 1


@pytest.mark.parametrize("field", ["intercept", "config"])
async def test_a_disabled_group_child_may_be_edited(
    resolver: FakeResolver, ledger: Ledger, field: str
) -> None:
    """It declares no fiber, so the edit has nothing to apply to and its sibling stands."""
    sibling = provider("p", ledger)
    spec = Spec("c", ledger)
    child = Entry("c", "toy:consume_db", config=spec, disabled=True)
    edits: dict[str, Any] = {"intercept": frozendict({"db": "x"}), "config": Spec("c2", ledger)}
    runtime, loader = await load(tree(grouped("g", sibling, child)), resolver)
    group_uid = row_of(loader, "g").uid

    await reapply(runtime, loader, tree(grouped("g", sibling, replace(child, **{field: edits[field]}))))

    assert row_of(loader, "g").uid == group_uid
    assert loader.fiber_of("c") is None


async def test_a_failed_hook_leaves_every_later_arm_owed(resolver: FakeResolver, ledger: Ledger) -> None:
    """An edit of `intercept`, `config` and `disabled` whose hook raises: only what ran is kept."""
    live = Entry("a", "toy:touchy", config=Spec("a", ledger, value="first"))
    edited = replace(live, config=Spec("a", ledger, value="second"), intercept=frozendict({"db": "x"}))
    reader = Entry("p", "toy:provide_db", config=Spec("p", ledger))
    runtime, loader = await load(tree(live, reader), resolver)

    with pytest.raises(CordisError):
        async with asyncio.timeout(PATIENCE):
            await loader.apply(tree(edited, reader))
    held = loader.entry_of(row_of(loader, "a").uid)
    assert held is not None
    assert held.intercept == edited.intercept
    assert held.config is live.config


async def test_a_reassignment_of_an_entry_that_also_disables_is_one_retirement(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """The entry is not loaded once more in the new realm on its way out."""
    spec = Spec("a", ledger)
    before = isolated("a", "toy:provide_db", spec, {"db": "r"})
    after = replace(before, isolate=frozendict({"db": "s"}), disabled=True)
    runtime, loader = await load(tree(before), resolver)

    await reapply(runtime, loader, tree(after))

    assert ledger.acquired["a"] == 1


async def test_a_reassignment_with_a_new_config_loads_once(resolver: FakeResolver, ledger: Ledger) -> None:
    """No episode pairs the old payload with the new realm."""
    before = isolated("a", "toy:provide_db", Spec("a", ledger), {"db": "r"})
    after = isolated("a", "toy:provide_db", Spec("a2", ledger), {"db": "s"})
    runtime, loader = await load(tree(before), resolver)

    await reapply(runtime, loader, tree(after))

    assert (ledger.acquired["a"], ledger.acquired["a2"]) == (1, 1)
    assert bindings(runtime, (DB,)) == {("s", "db"): "value"}


@pytest.mark.parametrize("waiting", [True, False])
async def test_a_reassignment_onto_a_claimed_realm_is_refused(
    resolver: FakeResolver, ledger: Ledger, waiting: bool
) -> None:
    """O-Insert's premise holds of a reassignment too: the claimant standing there keeps it.

    The claimant is refused nothing whether it has installed yet or is waiting on a dependency.
    """
    first = Spec("bg", ledger)
    claimant = isolated("bg", "toy:consume_cache" if waiting else "toy:provide_db", first, {"db": "x"})
    if waiting:
        resolver.define("toy:gated", replace(provide_db, inject=frozendict({CACHE: None})))
        claimant = replace(claimant, url="toy:gated")
    mover = isolated("a", "toy:provide_db", Spec("a", ledger, value="a"), {"db": "y"})
    runtime, loader = await load(tree(claimant, mover), resolver)

    with pytest.raises(ProvisionConflict):
        async with asyncio.timeout(PATIENCE):
            await loader.apply(tree(claimant, replace(mover, isolate=frozendict({"db": "x"}))))
    await quiesce(runtime)

    assert loader.fiber_of("a") is None
    assert row_of(loader, "bg").outcome is None


async def test_patch_isolation_refuses_a_claimed_realm_and_writes_nothing(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """The public member checks the premise before Line 6."""
    holder = isolated("h", "toy:provide_db", Spec("h", ledger, value="h"), {"db": "x"})
    mover = isolated("a", "toy:provide_db", Spec("a", ledger, value="a"), {"db": "y"})
    runtime, loader = await load(tree(holder, mover), resolver)
    fiber = row_of(loader, "a")
    moved = replace(mover, isolate=frozendict({"db": "x"}))

    with pytest.raises(ProvisionConflict):
        await loader.patch_isolation(moved, frozendict({DB: loader.realms["x"]}))

    assert fiber.ctx.realms(frozenset({DB}))[DB] is loader.realms["y"]
    assert loader.entry_of(fiber.uid) == mover
    assert fiber.state is FiberState.ACTIVE


async def test_two_entries_exchange_realms_in_place(resolver: FakeResolver, ledger: Ledger) -> None:
    """Each is checked against where the other is going, so neither is rebuilt."""
    one = isolated("a", "toy:provide_db", Spec("a", ledger, value="a"), {"db": "r"})
    two = isolated("b", "toy:provide_db", Spec("b", ledger, value="b"), {"db": "s"})
    runtime, loader = await load(tree(one, two), resolver)
    before = (row_of(loader, "a").uid, row_of(loader, "b").uid)

    await reapply(
        runtime,
        loader,
        tree(replace(one, isolate=two.isolate), replace(two, isolate=one.isolate)),
    )

    assert (row_of(loader, "a").uid, row_of(loader, "b").uid) == before
    assert bindings(runtime, (DB,)) == {("s", "db"): "a", ("r", "db"): "b"}


def reader(entry_id: str, ledger: Ledger, /, **fields: Any) -> Entry:
    """A consumer of `DB` whose unload its provider has to wait for."""
    return Entry(id=entry_id, url="toy:lingering_consume_db", config=Spec(entry_id, ledger), **fields)


def at(entry: Entry, realm: str | None, /) -> Entry:
    """`entry` with `DB` isolated onto `realm`, or (`None`) not isolated."""
    return replace(entry, isolate=frozendict({} if realm is None else {"db": realm}))


@pytest.mark.parametrize("gained", ["entry", "group child"])
async def test_the_realm_a_reassignment_leaves_is_free_for_a_creation_of_the_same_round(
    resolver: FakeResolver, ledger: Ledger, gained: str
) -> None:
    """The mover's binding is withdrawn, its dependents down, before anything new is set there."""
    one, consumer, two = provider("a", ledger), reader("c", ledger), provider("b", ledger)
    held = () if gained == "entry" else (grouped("g"),)
    added = two if gained == "entry" else grouped("g", two)
    await _reaches(
        tree(one, consumer, *held),
        tree(at(one, "y"), consumer, added),
        ("a", "b", "c"),
        resolver,
    )


async def test_the_realm_a_reassignment_leaves_is_free_for_another_reassignment(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """One provider takes the place another moves out of, in one round."""
    one, two, consumer = provider("a", ledger), provider("b", ledger), reader("c", ledger)
    await _reaches(
        tree(one, at(two, "z"), consumer),
        tree(at(one, "y"), two, consumer),
        ("a", "b", "c"),
        resolver,
    )


async def test_an_exchange_of_realms_waits_for_both_to_have_left(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """Neither installs where the other has not yet withdrawn, and neither is rebuilt."""
    one, two = at(provider("a", ledger), "r"), at(provider("b", ledger), "s")
    consumer = at(reader("c", ledger), "s")  # only `b`'s unload is slow
    runtime, loader = await load(tree(one, two, consumer), resolver)
    before = (row_of(loader, "a").uid, row_of(loader, "b").uid)

    await reapply(runtime, loader, tree(at(one, "s"), at(two, "r"), consumer))

    assert (row_of(loader, "a").uid, row_of(loader, "b").uid) == before
    assert entry_states(loader, "a", "b", "c") == dict.fromkeys(("a", "b", "c"), FiberState.ACTIVE)
    assert bindings(runtime, (DB,)) == {("s", "db"): "a", ("r", "db"): "b"}


async def test_a_reassignment_splices_no_binding_another_entry_installed(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """Lines 10-14 move the entry's own binding: the slot it left may hold another mover's."""
    one, two = at(provider("a", ledger, "toy:once_db"), "r"), at(provider("b", ledger), "z")
    runtime, loader = await load(tree(one, two), resolver)

    await reapply(runtime, loader, tree(at(one, "s"), at(two, "r")))

    assert bindings(runtime, (DB,)) == {("r", "db"): "b"}


@pytest.mark.parametrize("claimant", ["created", "repointed"])
@pytest.mark.parametrize("url", ["toy:maker", "toy:declining_maker"])
async def test_a_claim_a_revision_frees_is_free_in_the_same_round(
    resolver: FakeResolver, ledger: Ledger, url: str, claimant: str
) -> None:
    """A new configuration under which a component no longer instantiates its provider: the claim
    is another's in the same round, whether or not a hook was asked before the revision."""
    before = Entry("m", url, config=Spec("m", ledger, value="with"))
    after = Entry("m", url, config=Spec("m", ledger, value="without"))
    held = () if claimant == "created" else (Entry("b", "toy:consume_cache", config=Spec("b", ledger)),)
    await _reaches(tree(before, *held), tree(after, provider("b", ledger)), ("m", "b"), resolver)


async def test_a_round_cancelled_after_its_movers_left_brings_them_back(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """A mover is out of service while the round's other updates run: cancelled there, it still
    loads again, as a cancellation of its own unload leaves it (§11.8)."""
    gate = asyncio.Event()
    moved = at(provider("p", ledger), "alpha")
    held = Spec("q", ledger, gate=gate, accept=False)  # the hook declines: a revision
    other = Entry("q", "toy:tracked_slow", config=held)
    runtime, loader = await load(tree(moved, other), resolver)
    revised = replace(other, config=replace(held, value="q2"))

    round_one = asyncio.ensure_future(loader.apply(tree(at(moved, "beta"), revised)))
    async with asyncio.timeout(PATIENCE):  # until `p` has left and `q`'s revision is waiting
        while tag(row_of(loader, "q")) is not FiberState.UNLOADING:
            await asyncio.sleep(0)
    assert tag(row_of(loader, "p")) is FiberState.INACTIVE
    round_one.cancel()
    with pytest.raises(asyncio.CancelledError):
        await round_one
    gate.set()
    await quiesce(runtime)

    assert tag(row_of(loader, "p")) is FiberState.ACTIVE
    assert bindings(runtime, (DB,)) == {("beta", "db"): "p"}


@pytest.mark.parametrize("how", ["round", "root"])
async def test_a_use_refused_at_its_insert_is_released(
    resolver: FakeResolver, ledger: Ledger, how: str
) -> None:
    """The fiber O-Insert refused is held by nothing once its entry is gone (Corollary 69)."""
    runtime, loader = await load(tree(), resolver)
    lost: list[weakref.ref[Any]] = []
    for _ in range(5):
        if how == "round":
            await reapply(runtime, loader, tree(provider("a", ledger), provider("b", ledger)))
            fibers = [row_of(loader, "a"), row_of(loader, "b")]
            lost.extend(weakref.ref(fiber) for fiber in fibers if fiber.outcome is not None)
            del fibers
            await reapply(runtime, loader, tree())
        else:
            fibers = [cast(Fiber, runtime.root.use(provide_db, Spec("u", ledger))) for _ in range(2)]
            for _ in range(TURNS):  # `idle()` would raise the refusal, which is not the subject
                await asyncio.sleep(0)
            await runtime.settle()
            lost.extend(weakref.ref(fiber) for fiber in fibers if fiber.outcome is not None)
            winner = next(fiber for fiber in fibers if fiber.outcome is None)
            assert isinstance(winner, Fiber)
            winner.retire()
            async with asyncio.timeout(PATIENCE):
                await winner
            runtime.remove(winner)
            del fibers, winner

    gc.collect()
    assert len(lost) == 5
    assert [ref for ref in lost if ref() is not None] == []
    assert len(runtime.root.fiber.dispose.chain) == 0


# --- what the loader refuses ---------------------------------------------------------------


async def test_two_key_objects_of_one_name_are_refused(resolver: FakeResolver, ledger: Ledger) -> None:
    """`Loader.keys` is "one `Key` object per name, shared", and it says so (§1.2).

    `Key` equality is by `name` alone while `own_realm` is drawn per *object*, so a second
    `Key("db")` compares and hashes equal to the first and still resolves to a second store
    slot: `inject`/`provide` see one key while `ρ` sees two. Nothing else in the package can
    catch it, which is why the index that hands the loaded components' own key objects out is
    where the refusal lives.
    """
    twin: Key[str, Any] = Key("db")
    resolver.define("toy:twin", replace(provide_db, provide=frozenset({twin})))
    configuration = tree(
        Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger)),
        Entry(id="q", url="toy:twin", config=Spec(name="q", ledger=ledger)),
    )

    with pytest.raises(CordisError) as raised:
        await load(configuration, resolver)
    assert "two distinct Key objects are named 'db'" in str(raised.value)


async def test_a_group_config_must_be_its_child_entries(resolver: FakeResolver, ledger: Ledger) -> None:
    """Paper line 3419 fixes one shape for a group's config, and anything else is refused.

    `Entry.config` is `Any` (Definition 81), so the check cannot be a type annotation. The
    refusal happens inside the `group` fiber's own effect function, which is §4.4's Failure
    route: the error is the fiber's `outcome` beside an `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` state (R-G) and its
    siblings are untouched.
    """
    runtime, loader = await load(
        tree(
            Entry(id="g", url="cordis:group", config={"p": "toy:provide_db"}),
            Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger)),
        ),
        resolver,
    )

    fiber = row_of(loader, "g")
    assert fiber.state is FiberState.INACTIVE
    assert isinstance(fiber.outcome, CordisError)
    assert "list of child entries" in str(fiber.outcome)
    assert row_of(loader, "p").state is FiberState.ACTIVE  # the sibling is unaffected


async def test_include_refuses_a_payload_naming_both_sources(
    resolver: FakeResolver, ledger: Ledger, tmp_path: Path
) -> None:
    """Exactly one of `path`/`url` is set (§1.13): both is as refused as neither."""
    external = tmp_path / "nested.json"
    external.write_text(format_tree(tree()), encoding="utf-8")
    payload = IncludeConfig(path=external, url=external.as_uri())
    runtime, loader = await load(tree(Entry(id="i", url="cordis:include", config=payload)), resolver)

    fiber = row_of(loader, "i")
    assert fiber.state is FiberState.INACTIVE
    assert isinstance(fiber.outcome, CordisError)
    assert "both" in str(fiber.outcome)


def test_a_loader_refuses_a_foreign_host() -> None:
    """A `Loader` drives a cordis `Runtime`, and `HostLike` is not enough to say so.

    Algorithm 7's two in-place writes go through `Runtime.rewrite_context` and the revision
    composite through `Runtime.remove`, neither of which `model.HostLike` carries, so the
    narrowing happens once at construction rather than at the first reassignment.
    """
    foreign = FakeContext(FakeHost(), FakeFiber(uid=1))
    with pytest.raises(CordisError) as raised:
        Loader(foreign, resolver=FakeResolver(CATALOGUE))  # type: ignore[arg-type]
    assert "rewrite_context" in str(raised.value)


async def test_entry_of_an_unregistered_uid_is_none(resolver: FakeResolver, ledger: Ledger) -> None:
    """Line 3362's binding, read backwards: a fiber no entry declares answers `None`.

    The loader's own service fiber is one such row — it is published at a private key for
    `group` and `include` to declare and is not an entry of any configuration — so this is the
    answer a reader of the reverse direction has to be able to get.
    """
    children = (Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger)),)
    runtime, loader = await load(tree(Entry(id="g", url="cordis:group", config=children)), resolver)
    declared = {row.uid for row in runtime.rows() if loader.entry_of(row.uid) is not None}

    assert declared == {row_of(loader, name).uid for name in ("g", "p")}
    assert loader.entry_of(10_000) is None


async def test_a_gained_child_may_isolate_a_sibling_gained_with_it(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """Every component of a grafted list is indexed before any of its entries resolves a name.

    `resolve_names` is total over the names an entry gives and raises `UnknownKey` otherwise
    (§1.11), so a child isolating a key only a *later* sibling's component declares would
    otherwise fail on the list's order alone — the paper's `db`-for-the-subgroup example
    (lines 3424-3431) written at the leaf instead of at the branch. `Loader.apply` states the
    discipline and gets it for free for a group it creates, because the key index recurses into
    a `group`-shaped config; a group that *gains* children through its `update` hook reaches
    the loader only through the graft, so the discipline has to live there.
    """
    kept = Entry(id="k", url="toy:consume_db", config=Spec(name="k", ledger=ledger))
    runtime, loader = await load(tree(Entry(id="g", url="cordis:group", config=(kept,))), resolver)
    before = row_of(loader, "g").uid
    assert "cache" not in loader.keys  # nothing loaded so far declares it

    # The consumer comes first in the list and isolates `cache`, which only the provider behind
    # it declares; both are new to this group in this one round.
    consumer = isolated("c", "toy:consume_db", Spec(name="c", ledger=ledger), {"cache": "alpha"})
    provider = isolated("p", "toy:provide_two", Spec(name="p", ledger=ledger), {"cache": "alpha"})
    mark = len(resolver.loads)
    await reapply(runtime, loader, tree(Entry(id="g", url="cordis:group", config=(kept, consumer, provider))))
    resolved = resolver.loads[mark:]

    assert row_of(loader, "g").uid == before  # applied in place, not a rebuild
    # And the two passes cost one `Resolver.load` per url, not two: `load` is what a real
    # driver implements with `importlib` (§1.13), so the indexing pass hands its own
    # `Component` to the instantiating one rather than asking the resolver again.
    assert resolved.count("toy:provide_two") == 1
    assert resolved.count("toy:consume_db") == 1
    assert loader.keys["cache"] is CACHE
    assert bindings(runtime, (DB, CACHE)) == {("db", "db"): "value", ("alpha", "cache"): "cache:value"}
    assert entry_states(loader, "c", "p") == {"c": FiberState.ACTIVE, "p": FiberState.ACTIVE}


async def test_an_included_entry_may_isolate_a_key_a_later_one_declares(
    resolver: FakeResolver, ledger: Ledger, tmp_path: Path
) -> None:
    """The same discipline for an `include`d subtree, whose components no earlier pass has seen.

    `Loader.apply` indexes the configuration it was handed; an included file is read inside the
    `include` fiber's own effect function, so its entries are grafted as one list and every
    component in it — across the file's named sub-configurations too — is loaded before the
    first `isolate` name is resolved.
    """
    resolver.define("toy:provide_two", fixed(provide_two, Spec(name="p", ledger=ledger)))
    resolver.define("toy:consume_db", fixed(consume_db, Spec(name="c", ledger=ledger)))
    external = tmp_path / "nested.json"
    # The root-level entry isolates `cache`, which only the component behind the entry in the
    # file's named sub-configuration declares, and `_flatten` reads the root's own entries
    # first — so this fails on the file's shape alone unless the whole subtree is indexed first.
    external.write_text(
        format_tree(
            tree(
                Entry(id="c", url="toy:consume_db", isolate=frozendict({"cache": "alpha"})),
                deeper=tree(Entry(id="p", url="toy:provide_two", isolate=frozendict({"cache": "alpha"}))),
            )
        ),
        encoding="utf-8",
    )
    runtime, loader = await load(
        tree(Entry(id="i", url="cordis:include", config=IncludeConfig(path=external))), resolver
    )

    assert row_of(loader, "i").state is FiberState.ACTIVE
    assert loader.keys["cache"] is CACHE
    assert bindings(runtime, (DB, CACHE)) == {("db", "db"): "value", ("alpha", "cache"): "cache:value"}
    assert entry_states(loader, "c", "p") == {"c": FiberState.ACTIVE, "p": FiberState.ACTIVE}


async def test_revision_cycles_release_the_rows_they_remove(resolver: FakeResolver, ledger: Ledger) -> None:
    """§11 through the loader: `revise` is `retire` → `await` → `remove` → reinstantiate, and
    the row it removes is **released**, not merely unregistered.

    This is §9.9's mount/retire measurement at the loader's own route, which is the one a host
    actually runs. `_retract` retires through `fiber.retire()` and never disposes the handle
    `ctx.use` armed, so the engine's own self-discard cannot reach the entry here: what releases
    it is O-Remove's release. Without that, the entry stays on the parent's accumulator and
    keeps the removed fiber, its context and its `Spec` reachable — one more of each per
    revision, for the life of the parent.

    The parent is the frame the entry was instantiated on (`record.on`), read here as the
    removed row's own `π`, and the assertion is through the public surface: the chain length on
    `FiberLike.dispose` and a `weakref` per revised fiber. `gc.collect()` is needed because a
    `Fiber` and its `Context` hold each other (Algorithm 4 Line 8).
    """
    entry = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    runtime, loader = await load(tree(entry), resolver)
    # The parent is read without binding the row it holds: a local naming the first fiber would
    # keep that one alive by itself and the count below would be off by exactly one.
    parent = row_of(loader, "p").parent.fiber
    before = len(parent.dispose.chain)
    alive: list[weakref.ref[Fiber]] = []
    turns = 60

    for _ in range(turns):
        current = row_of(loader, "p")
        alive.append(weakref.ref(current))
        async with asyncio.timeout(PATIENCE):
            await loader.revise(entry)
        await quiesce(runtime)
        assert not any(row is current for row in runtime.rows())  # O-Remove dropped the row
        del current
        # One live entry per revision, never one more: the fresh `ctx.use` pushes its own and
        # the removal releases the one the row it replaced was retired by.
        assert len(parent.dispose.chain) == before

    gc.collect()
    assert [ref for ref in alive if ref() is not None] == []
    assert len(alive) == turns
    assert row_of(loader, "p").state is FiberState.ACTIVE
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}


async def test_disable_and_enable_cycles_release_the_rows_they_remove(
    resolver: FakeResolver, ledger: Ledger
) -> None:
    """The same for §5.2.1's `disabled` round trip, which routes through `revise` as well.

    `disable` is `fiber.retire()` alone (line 3423: the entry declares no fiber), so the row is
    retired long before anything removes it, and `enable` reaches `revise` — whose `_retract`
    is what finally drops the row. A `disabled` entry whose fiber was never removed is the one
    shape that would keep *two* entries on the parent's chain per cycle, and it does not.
    """
    entry = Entry(id="p", url="toy:provide_db", config=Spec(name="p", ledger=ledger))
    runtime, loader = await load(tree(entry), resolver)
    parent = row_of(loader, "p").parent.fiber
    before = len(parent.dispose.chain)
    alive: list[weakref.ref[Fiber]] = []

    for _ in range(40):
        current = row_of(loader, "p")
        alive.append(weakref.ref(current))
        async with asyncio.timeout(PATIENCE):
            await loader.disable(entry)
        await quiesce(runtime)
        assert current.retired is True
        async with asyncio.timeout(PATIENCE):
            await loader.enable(entry)
        await quiesce(runtime)
        assert row_of(loader, "p") is not current
        del current
        assert len(parent.dispose.chain) == before

    gc.collect()
    assert [ref for ref in alive if ref() is not None] == []
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}


async def test_revising_an_entry_takes_the_rows_it_used_in_turn_however_slowly_they_leave() -> None:
    """A row used by a row an entry used is retired only as its own parent unloads, which is
    after the entry's fiber is down. O-Remove's `∀m. π_m ≠ n` wants it gone first, so the
    retraction awaits the rows beneath an entry from the top and removes them from the bottom."""
    gone: list[str] = []

    @component(provide=(DB,))
    def grandchild(ctx: Context, config: None) -> None:
        ctx.set(DB, "value")

    @component()
    def child(ctx: Context, config: None) -> Inverse:
        ctx.use(grandchild)

        async def slow() -> None:  # runs before the use is undone: the grandchild leaves late
            await asyncio.sleep(0.02)
            gone.append("child")

        return slow

    @component()
    def parent(ctx: Context, config: None) -> None:
        ctx.use(child)

    runtime, loader = await load(tree(Entry(id="p", url="toy:parent")), FakeResolver({"toy:parent": parent}))
    before = {row.uid for row in runtime.rows()}
    async with asyncio.timeout(PATIENCE):
        await loader.revise(Entry(id="p", url="toy:parent"))
    await quiesce(runtime)
    assert gone == ["child"] and len(tuple(runtime.rows())) == 3
    assert before.isdisjoint(row.uid for row in runtime.rows())
    assert bindings(runtime, (DB,)) == {("db", "db"): "value"}
