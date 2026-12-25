"""The shell for entries and managed realms (DESIGN.md §1.13, paper §5.2.1).

A public path under the root gate.

`group`, `include` and `hmr` live inside `libs/cordis` as a deliberate, scoped deviation
(OD-11): the paper treats all three as ordinary components *outside* the core, which this
repository would express as three workspace members, but the owner's scope for this phase is
`libs/cordis` only. Each imports nothing the core does not already expose publicly, so lifting
them out later is a file move. The one thing that cannot ship is a third-party parser:
**cordis is standard-library-only**, so `include` parses JSON and takes any other parser by
injection.

Five things this module decides that §1.13 states only in prose, each written down here
because a reader who meets the code first cannot infer any of them from a signature:

1. **An entry's context is a *frame* the loader derives and owns.** `Entry` is a frozen record
   of six fields (Definition 81) and carries no context, so "`entry.ctx`" of Algorithm 7 is
   realized as one `Context` per entry: `on.derive_for(on.fiber)`, with `ρ` and `ι` written
   into it through `Runtime.rewrite_context`, and the entry's fiber instantiated **on** it. The
   fiber's own context (Algorithm 4 Line 8) is therefore derived *from* the frame, as is every
   context below it, which is exactly what eq. 64 needs of Algorithm 7 Lines 6 and 8: a tag or
   a `ρ'` written on the frame afterwards is read by contexts derived from it before.
   Writing `ρ` on the frame **before** `frame.use(...)` is load-bearing a second time —
   `Context.use` checks O-Insert's disjointness premise eagerly at `(key, realm)` pairs, so a
   late `ρ` would check it at the default realms.

2. **`group` and `include` reach the loader through a private key.** Both are module-level
   `Component`s whose `apply` takes `(ctx, config)` and nothing else, while loading a child
   entry needs the `Resolver`, the name→`Key` index and the realm table — all the `Loader`'s.
   So the loader publishes itself at `_LOADER` through one internal service component
   (`_LOADER_SERVICE`, an ordinary `ctx.set`), and the two declare `_LOADER` in their `inject`.
   That is the paper's own shape for them ("ordinary components resting on the instantiation
   primitive", line 3387) and it buys the load order for free: a `group` fiber cannot run its
   `apply` until `_LOADER` is committed, because that is what L-Begin means. The service is
   instantiated lazily, only for a composition that actually holds such an entry.

3. **`@component` is not available here.** §3.1 gives `loader` no `authoring` row, so the two
   components below are built by calling `Component(...)` directly. Nothing is lost: the
   decorator's whole body is that constructor call plus `_normalize_inject`.

4. **Every release of a claim is applied before anything new claims, and awaits divide the
   phases.** A configuration that moves a provision releases and claims one `(key, realm)` pair.
   O-Insert's disjointness premise is read over the whole registry including a retired row that
   has not been removed yet (Lemma 62(2)), and a slot holds one binding until the inverse that
   installed it has run. Issuing both together would raise `ProvisionConflict`, or fail the
   newcomer for good with `AlreadyProvided`, for a reconciliation the paper's own endpoint
   argument says is fine. So a round retracts the entries that go, then takes every entry it
   reassigns in place out of service, then applies the other changes, and only then brings the
   reassigned ones back and creates. Within a phase the work is concurrent (line 3410). §11.26
   lists what releases a claim.

5. **An entry whose component declares an `update` hook is instantiated against a cell.**
   §1.13 gives the loader one `ConfigCell` per entry, which "`Instantiation.apply_for` closes
   over": `_instantiate` builds the cell and hands it to `Context.use(component, cell=cell)`,
   whose `apply_for` is then `component.bind_cell(component, cell)` and reads `cell.payload` at
   each episode, so `apply_config` can write a new payload and call the hook with no reload. A
   component declaring no hook gets no cell and is bound with `bind_config`, which is the
   paper's reading with no deviation at all. (`Context.use`'s `cell` keyword was added at the
   wave-6 integration: `use` built the `Instantiation` itself and took no prepared one, so the
   loader shipped a `dataclasses.replace` wrapper and `bind_cell` had no caller.)
"""

import asyncio
import dataclasses
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from cordis.component import Component, ConfigCell
from cordis.composition import (
    Change,
    Entry,
    IsolationPatch,
    Splice,
    Tree,
    affected,
    applied_after,
    parse_tree,
    plan_isolation,
    plan_splice,
    realms_for,
    reconcile_children,
    resolve_names,
    tree_from_data,
)
from cordis.context import Context
from cordis.decisions import Claim, plan_insert
from cordis.effects import Effect
from cordis.errors import CordisError, ProvisionConflict, RecoveryFailed, UnknownKey
from cordis.fiber import Fiber
from cordis.keys import Key, NoTarget, Realm, Uid
from cordis.model import FiberLike, FiberState, Intercepts, Realms
from cordis.registry import Runtime

__all__ = [
    "Booted",
    "IncludeConfig",
    "Loader",
    "Resolver",
    "boot",
    "group",
    "include",
    "read_tree",
]


class Resolver(Protocol):
    """The `url` → component mapping (Definition 81) and `get_imports`.

    A `Protocol` because it is a stateful capability with one real driver (`importlib`) and a
    fake in tests, which is this repository's stated test for a Protocol seam.
    """

    def load(self, url: str) -> Component[Any]:
        """The component a url resolves to."""
        ...

    def imports(self, url: str) -> frozenset[str]:
        """The modules that url **directly imports** (forward edges only)."""
        ...


@dataclass(frozen=True, slots=True)
class IncludeConfig:
    """`include`'s payload.

    Exactly one of `path`/`url` is set; `parse is None` means `json.loads`. §5.2.1 says
    "YAML or JSON", and cordis stays standard-library-only, so the capability is not lost,
    only un-vendored: a host that wants YAML supplies `yaml.safe_load` here.
    """

    path: Path | None = None
    url: str | None = None
    parse: Callable[[str], Any] | None = None


@dataclass(frozen=True, slots=True)
class Booted:
    """A runtime brought up from a configuration."""

    runtime: Runtime
    loader: Loader


@dataclass(slots=True)
class _Record:
    """One entry's realization: the binding line 3362 says runs in both directions.

    Mutable, because every member of `Change` but `rebuild` keeps the fiber and rewrites a
    field of the record, and `rebuild` keeps the record's id and replaces the rest.

    `tags` is the loader's own copy of what it has written into `frame`'s delimiter overlay.
    `Context.rewrite` replaces an overlay rather than merging into it (its one mutator takes
    whole tables), so a second reassignment touching another key has to re-send the tags the
    first one wrote, and the only reader that could recover them is the overlay itself — which
    is `Context._tags`, a `_name` nothing outside `context.py` may read.
    """

    entry: Entry
    component: Component[Any]
    on: Context
    frame: Context
    fiber: Fiber
    cell: ConfigCell[Any] | None
    realms: Realms
    tags: frozendict[Key[Any, Any], object]
    shared: frozenset[str]
    local: frozenset[Key[Any, Any]]


@dataclass(frozen=True, slots=True)
class _Move:
    """One reassignment of a round, between its entry leaving service and coming back.

    `patch` is `None` where `Δ` is empty and nothing left. `shared` and `local` are the realms
    the entry held before, which are counted out once it is back.
    """

    record: _Record
    entry: Entry
    patch: IsolationPatch | None
    shared: frozenset[str]
    local: frozenset[Key[Any, Any]]


def _fresh_tag() -> object:
    """Algorithm 7 Line 6's "fresh tag": an atom compared by equality and nothing else.

    A bare `object()` is the smallest thing with identity equality, which is all eq. 64 asks
    of a delimiter — and drawing it afresh per reassignment is what makes `γ'[δ_k] = d₁` mean
    "derived from the entry's context *since this reassignment*".
    """
    return object()


def _first_raise(results: list[Any], /) -> None:
    """Re-raise the first exception a `return_exceptions=True` gather collected, or return.

    `Loader.apply` needs both halves of what a bare `gather` cannot give at once: the caller
    seeing the first failure, and the round having stopped moving before the applied-tree
    record is computed over it (`apply`'s own docstring). A bare `gather` gives the first and
    not the second; this gives both, in the entries' own order, so which exception a round
    reports does not turn on which task happened to finish first.
    """
    for result in results:
        if isinstance(result, BaseException):
            raise result


def _flatten(tree: Tree, /, prefix: str = "") -> dict[str, tuple[Entry, ...]]:
    """`Tree` as one entry list per path, which is what `reconcile_children` diffs.

    A `Tree`'s `children` are **named sub-configurations**, not a group's child list: a group
    entry carries its children in its own `config` (lines 3419-3420, and
    `composition`'s `{"kind": "entries"}` envelope), and `include` grafts a subtree on its own
    fiber. So the children here are a record-level grouping, and the loader reconciles each
    path's entry list against the same path's previous one: an entry moved between two paths is
    one removal and one creation, which §5.2.1's keyed diff is exactly as happy to express.

    **Ids are not rewritten by the path.** `realms_for` tags a local realm by `entry.id`, which
    the entry "carries with it wherever it moves" (lines 3427-3429), so namespacing the id
    would move every local binding under a renamed subtree. An id is therefore expected unique
    across the whole configuration, and `Loader._instantiate` refuses a duplicate.
    """
    found = {prefix: tree.entries}
    for name, child in tree.children.items():
        found.update(_flatten(child, f"{prefix}{name}/"))
    return found


def _places(paths: Mapping[str, tuple[Entry, ...]], /) -> dict[str, dict[str | None, Entry]]:
    """Each id the configuration names, under each group id that lists it (`None`: no group)."""
    found: dict[str, dict[str | None, Entry]] = {}
    pending: list[tuple[str | None, tuple[Entry, ...]]] = [(None, entries) for entries in paths.values()]
    while pending:
        group_id, entries = pending.pop()
        for entry in entries:
            found.setdefault(entry.id, {})[group_id] = entry
            if isinstance(entry.config, tuple) and all(isinstance(item, Entry) for item in entry.config):
                pending.append((entry.id, entry.config))
    return found


def _entries_of(config: Any, /) -> tuple[Entry, ...]:
    """A `group`-shaped config as a tuple of entries, refusing anything else.

    `Entry.config` is `Any` (Definition 81), and line 3419 fixes one shape: "an
    `@cordisjs/group` entry's config **is** its list of child entries".
    """
    if isinstance(config, tuple) and all(isinstance(item, Entry) for item in config):
        return config
    raise CordisError(
        f"a group entry's config is its list of child entries (paper line 3419), and this one "
        f"is {config!r}. Write a `tuple[Entry, ...]`, which is also the shape "
        f"`composition.format_tree` round-trips."
    )


def _source_text(config: IncludeConfig, /) -> str:
    """`include`'s external configuration as text.

    `path` is read from the filesystem; `url` is opened with `urllib.request` — stdlib, so no
    dependency enters `pyproject.toml` — and is the host's own configuration reference, read
    once at load. Exactly one of the two is set (§1.13), and a payload setting both or neither
    is refused rather than silently preferring one.
    """
    if (config.path is None) == (config.url is None):
        raise CordisError(
            "an include entry sets exactly one of `path` and `url`, and this one sets "
            f"{'both' if config.path is not None else 'neither'}: "
            f"IncludeConfig(path={config.path!r}, url={config.url!r})"
        )
    if config.path is not None:
        return config.path.read_text(encoding="utf-8")
    url = config.url if config.url is not None else ""
    with urllib.request.urlopen(url) as source:  # the host's own configuration reference
        raw: bytes = source.read()
    return raw.decode("utf-8")


def _tree_of(config: IncludeConfig, text: str, /) -> Tree:
    """The grafted subtree, through the injected parser.

    With no parser this is `composition.parse_tree` (JSON). With one — `yaml.safe_load`, the
    capability §5.2.1 names and cordis does not vendor — its result goes straight to
    `composition.tree_from_data`, the one reader both routes end at, so a parser returning a
    date or a non-`str` key is refused with that reader's own field message rather than with a
    `TypeError` from a serializer it never asked for.
    """
    if config.parse is None:
        return parse_tree(text)
    return tree_from_data(config.parse(text))


def _descendants(runtime: Runtime, fiber: Fiber, /) -> tuple[Fiber, ...]:
    """Every registered row beneath `fiber`, **deepest first**.

    O-Remove's `∀m. π_m ≠ n` premise is what the order is for: a parent is removable only once
    its children are gone, which is the order §1.13 states in words for `revise` and §1.14 for
    HMR's swap. A row's parent is `row.parent.fiber` — the fiber whose context this one was
    instantiated on, which for an entry is the loader's (its frame is derived from the loader's
    context) and for a group's child is the group's.
    """
    rows = [row for row in runtime.rows() if isinstance(row, Fiber)]
    by_parent: dict[Uid, list[Fiber]] = {}
    for row in rows:
        parent = row.parent.fiber
        if parent is not row:
            by_parent.setdefault(parent.uid, []).append(row)
    ordered: list[Fiber] = []

    def walk(row: Fiber, /) -> None:
        for child in by_parent.get(row.uid, ()):
            walk(child)
            ordered.append(child)

    walk(fiber)
    return tuple(ordered)


class Loader:
    """The loader fiber; it holds the entry↔fiber binding **both ways** (paper line 3362)."""

    __slots__ = (
        "_applied",
        "_changing",
        "_ctx",
        "_keys",
        "_local",
        "_outgoing",
        "_records",
        "_resolver",
        "_runtime",
        "_service",
        "_shared",
        "_shared_refs",
        "_vacant",
    )

    def __init__(self, ctx: Context, *, resolver: Resolver) -> None:
        """Build an empty loader over the context its entries are instantiated on.

        The runtime is narrowed from `ctx.host` here rather than taken as a parameter: three
        members of §1.13 need `Runtime.rewrite_context`, `Runtime.remove` and `Runtime.notify`,
        and only the first two of those are on `HostLike`. A foreign `HostLike` is refused at
        construction rather than at the first reassignment.
        """
        host = ctx.host
        if not isinstance(host, Runtime):
            raise CordisError(
                f"a Loader drives a cordis Runtime, and {host!r} is not one. Build it on a "
                "context the runtime made (`Runtime.root`, or a fiber's own `ctx`): Algorithm "
                "7's in-place writes go through Runtime.rewrite_context, which HostLike does "
                "not carry."
            )
        self._ctx = ctx
        self._runtime = host
        self._resolver = resolver
        self._records: dict[str, _Record] = {}
        self._applied: dict[str, tuple[Entry, ...]] = {}
        self._changing = asyncio.Lock()
        self._keys: dict[str, Key[Any, Any]] = {}
        self._vacant: set[str] = set()
        self._outgoing: frozenset[Uid] = frozenset()
        self._shared: dict[str, Realm] = {}
        self._shared_refs: Counter[str] = Counter()
        self._local: dict[tuple[str, str], Realm] = {}
        self._service: Fiber | None = None

    def __repr__(self) -> str:
        return f"Loader(entries={len(self._records)}, realms={len(self._shared)})"

    # -- the two indexes --------------------------------------------------------------------

    @property
    def keys(self) -> Mapping[str, Key[Any, Any]]:
        """The name→`Key` index `composition.resolve_names` is given.

        Built from the `inject`/`provide` declarations of every component the loader has
        loaded; a name it does not hold is an `UnknownKey`. A name stays once indexed, and another
        `Key` object takes it only after every fiber declaring it has left service (§11.28).
        """
        return frozendict(self._keys)

    @property
    def realms(self) -> Mapping[str, Realm]:
        """**The rule `realms_for` cannot implement: a realm is discarded once no entry names it.**

        Shared realms are keyed by the string an entry's `isolate` names, with a per-name
        reference count over the entries naming it; a local realm (`isolate: true`) is keyed by
        `(entry.id, key)` and released with the entry. When a count reaches zero the `Realm` is
        dropped **after asserting its store slot is empty** — which it must be, the provider's
        own deactivation having emptied it (Corollary 69).
        """
        return frozendict(self._shared)

    def fiber_of(self, entry_id: str, /) -> Fiber | None:
        """The fiber an entry declares, or `None` for an id this loader does not hold.

        §1.13's "both directions" (line 3362) is not readable at all without this and
        `entry_of`: the table is `self._records`, and `under-exposed-access` forbids every
        reader outside this module — cordis's own tests included — from reaching a `_name`.
        """
        record = self._records.get(entry_id)
        return None if record is None else record.fiber

    def entry_of(self, uid: Uid, /) -> Entry | None:
        """The entry a fiber realizes, or `None` for a fiber no entry declares.

        The other direction of line 3362's binding: a component that "revises its own
        configuration or disables itself has the change written back to its entry", and the
        entry is what this answers.
        """
        for record in self._records.values():
            if record.fiber.uid == uid:
                return record.entry
        return None

    # -- the reconciliation -----------------------------------------------------------------

    async def apply(self, tree: Tree, /) -> None:
        """Reconcile to `tree` by issuing instantiations and retirements, **concurrently**.

        Paper line 3410: "the loader loads modules concurrently, where bringing up a large
        configuration spends its time" — Theorem 70 means there is no load order to arrange.
        **Not transactional**: §5.2.1 claims only Theorem 80's endpoint; only HMR's Algorithm 10
        is stated transactional.

        In phases, every release first (module docstring (4)), each phase concurrent in itself.
        It returns once every instantiation and retirement has been *issued* — which is what
        "a reconciliation is complete once its instantiations and retirements have been issued"
        (line 3399) means, and is why a caller that wants the composition *loaded* awaits
        `Runtime.settle`/`idle` after it. The retirements of phase 1 are awaited, because an
        O-Remove is what makes room for a later O-Insert. **Phase 1 retracts every entry that
        releases a claim, not only the removed ones** (§11.26): an entry the tree removes, moves
        to another group, disables or repoints, a reassignment that cannot be made in place, and
        a group's child with a new `config` that nothing can take in place.
        A reassignment made in place releases in phase 2 and claims in the last (`_reconcile`),
        so this waits for its entry to have unloaded too.

        **One round at a time** (§11.26): a round diffs against what the last one did, so a
        second caller waits for it.

        **The applied-tree record is advanced against what the round did, not against the plan,
        and it is advanced whether the round raised or not** (`composition.applied_after`, §11).
        It used to be written only after the whole round succeeded, with the stated consequence
        that "a mid-round raise leaves the applied-tree record un-advanced, so the next round
        re-diffs from the previous tree". That consequence was false and the re-diff was
        unrecoverable in both directions: a *survivor* of a half-done create round was not in
        the record, so every later round diffed it as a creation and `_instantiate` refused it
        as a duplicate id — while `apply` of a tree naming nothing issued nothing, the diff
        being empty, and left that fiber ACTIVE with the configuration naming it nowhere, which
        is Theorem 80's endpoint falsified by a round that *returned*. The other direction: a
        `revise` whose re-instantiation raised dropped the record while the entry stayed in the
        record, so `_dispatch` found no record for an entry it held and returned in silence for
        ever. Writing what happened closes both — a survivor is diffed as unchanged and can be
        removed, and an entry whose record is gone is diffed as a creation and comes back.

        **Each phase is gathered with `return_exceptions=True` and the first failure re-raised
        afterwards.** A bare `gather` returns at the first raise with its siblings still running,
        so the record would be computed over a half-finished round — a `revise` between its
        retraction and its re-instantiation reads exactly like an entry whose record was
        dropped, and the next round would instantiate a second fiber for it. The caller still
        sees the first exception; it now sees it once the round has stopped moving.

        **A cancellation is not a raise and is not rolled back** (§11.8). `gather` does not
        capture the cancellation of the task awaiting it: it cancels its children and re-raises,
        so this `finally` can run while an arm is still unwinding, and nothing here undoes what a
        cancelled arm did. `hmr` states that for Algorithm 10 in so many words (§1.14(3)) and a
        reconciliation round owes the same sentence. What is guaranteed instead is that the
        record stays true, which is why it is computed per applied **value** and not per entry
        id: `composition.applied_after` reads `_realized()`, so the edit an interrupted arm never
        made is diffed again by the next round and the endpoint stays reachable through `apply`.
        """
        async with self._changing:
            self._vacate()
            planned = _flatten(tree)
            # And the **diff** is taken against reality too, not only written against it: a
            # per-entry member called on its own — `revise` of a url whose `Resolver.load`
            # raises, `enable` of an entry that loses a `(key, realm)` race — drops a record
            # with no round to re-record it, so the same reconciliation is owed at the top as at
            # the bottom. Without it the first round after such a failure diffs that entry as
            # unchanged, dispatches nothing, and only the round *after* brings it back.
            self._applied = applied_after(self._applied, self._applied, self._realized())
            updates: list[tuple[Entry, tuple[Change, ...]]] = []
            creations: list[Entry] = []
            for path in sorted(frozenset(planned) | frozenset(self._applied)):
                for change in reconcile_children(self._applied.get(path, ()), planned.get(path, ())):
                    if change.kind == "create" and change.new is not None:
                        creations.append(change.new)
                    elif change.new is not None:
                        updates.append((change.new, change.changes))
            try:
                # Every component the round creates is loaded and its keys indexed before any
                # entry resolves a name: `resolve_names` is total over the names an entry gives
                # and raises `UnknownKey` otherwise, and an entry may legitimately isolate a key
                # another entry's component declares — a group isolating `db` for its children
                # is the paper's own example. Ahead of phase 1, so a url that cannot be loaded
                # takes nothing down.
                for entry in creations:
                    self._index(entry)
                await self._retract_all((*self._departing(_places(planned)), *self._recomposed(updates)))
                await self._retract_all(self._refused_moves(updates))
                await self._reconcile(updates, creations)
            finally:
                self._applied = applied_after(planned, self._applied, self._realized())

    async def _reconcile(
        self, updates: list[tuple[Entry, tuple[Change, ...]]], creations: list[Entry], /
    ) -> None:
        """What a round does after phase 1's retractions: **every release, then every claim**.

        A reassignment made in place is a release and a claim of one fiber, so it is taken in two
        halves. First each writes its `ρ'` (before anything suspends, so every O-Insert of the
        round is checked against where the entry is going) and leaves service. When all have
        left, the other changes are applied: each releases what it releases, and a child a
        group gains finds the slot empty. Last the reassigned entries come back, together with
        the creations and the entries the round holds no record of (one phase 1 retracted, or
        one the configuration enables). Two entries exchanging realms, or one taking another's,
        therefore never install where the other has not yet withdrawn.

        **An entry that has left is brought back whatever becomes of the round** (§11.8): a
        `refresh` is synchronous and the runtime owns the transition it spawns, so the `finally`
        holds for a cancellation at any of the awaits here.
        """
        moves: list[_Move] = []
        others: list[tuple[Entry, tuple[Change, ...]]] = []
        returning: list[tuple[Entry, tuple[Change, ...]]] = []
        results: list[Any] = []
        try:
            for entry, changes in updates:
                if entry.id not in self._records:
                    returning.append((entry, changes))
                    continue
                if "realms" in changes:
                    try:
                        moves.append(self._begin_move(entry))
                    except Exception as error:  # this entry's alone: the round goes on
                        results.append(error)
                        continue
                    changes = tuple(change for change in changes if change != "realms")
                others.append((entry, changes))
            leaving = [move for move in moves if move.patch is not None]
            left = await asyncio.gather(
                *(self._leave(move.record.fiber) for move in leaving), return_exceptions=True
            )
            stuck = [move for move, result in zip(leaving, left, strict=True) if result is not None]
            results.extend(left)
            results.extend(
                await asyncio.gather(
                    *(self._dispatch(entry, changes) for entry, changes in others), return_exceptions=True
                )
            )
            results.extend(
                await asyncio.gather(
                    *(self._finish_move(move) for move in moves if move not in stuck),
                    *(self._dispatch(entry, changes) for entry, changes in returning),
                    *(self._create(entry) for entry in creations),
                    return_exceptions=True,
                )
            )
        finally:
            for move in moves:
                self._runtime.refresh(move.record.fiber)
        _first_raise(results)

    def _begin_move(self, entry: Entry, /) -> _Move:
        """Claim the realms a reassigned entry now names and take it out of its old ones.

        The new names are counted before the old are counted out (`_finish_move`): an old
        realm's slot is only empty once the entry has left it, and `release_realm` asserts
        exactly that.
        """
        isolate, _intercepts = resolve_names(entry, self._keys.get)
        record = self._record_for(entry.id)
        held_shared, held_local = record.shared, record.local
        realms = self._realms_for_entry(entry, isolate)
        self._claim_realms(entry, isolate)
        record.shared = frozenset(v for v in isolate.values() if isinstance(v, str))
        record.local = frozenset(k for k, v in isolate.items() if v is True)
        patch = self._redirect(entry, realms)  # premise: `_refused_moves`
        return _Move(record=record, entry=entry, patch=patch, shared=held_shared, local=held_local)

    async def _finish_move(self, move: _Move, /) -> None:
        """Bring a reassigned entry back and count out the realms it no longer names."""
        if move.patch is not None:
            await self._arrive(move.entry, move.patch)
        # Only the local keys the new `isolate` has stopped isolating: a local realm has no
        # reference count, so `_release_realms` pops unconditionally and the surviving ones
        # must not be handed to it (see its docstring).
        self._release_realms(move.entry.id, move.shared, move.local - move.record.local)

    def apply_metadata(self, entry: Entry, intercepts: Intercepts, /) -> None:
        """**§5.2.1's `metadata` change** (paper line 3415).

        One call to `runtime.rewrite_context(entry.ctx, intercepts=...)`: synchronous, no
        transition, no `notify` — which is the paper's own claim about it, and which is
        realizable only because the intercept table resolves through the parent chain (§1.4).

        The entry's table is its own `ν` alone: `Context` merges it onto the enclosing group's at
        each read, so every context derived from this frame sees the new value, including one
        that intercepts the same key.
        """
        record = self._record_for(entry.id)
        # Only the field this member realizes (§11.26): the entry's other edits are still owed.
        record.entry = dataclasses.replace(record.entry, intercept=entry.intercept)
        self._runtime.rewrite_context(record.frame, intercepts=intercepts)

    async def apply_config(self, entry: Entry, config: Any, /) -> None:
        """**§5.2.1's `config` change** (paper lines 3417-3418).

        The loader owns **one `ConfigCell` per entry**, which the instantiation closes over;
        this writes the new payload into that cell and calls the component's declared
        `update(ctx, old, new)` hook. `True` ("I applied it") ends there. `False`, or **no
        declared hook at all**, falls back to `self.revise(entry)`, which is §4.4
        Configuration's composite and the calculus's own answer — so a component that declares
        nothing gets the paper's semantics with no deviation.

        The cell is written **before** the hook runs and is left written on either answer: on
        `True` the hook has applied it, and on `False` the fresh fiber `revise` builds reads
        the new payload out of the entry it is rebuilt from. A hook that **raises** applied
        nothing, so the cell goes back to the old payload (§11.26).

        **The record's entry is written only where the hook answered `True`** (§11.8): that
        answer is what realizes the payload in place, and on any other route — the hook raising,
        `False`, no hook, a non-ACTIVE fiber — it is `revise` that realizes it, through the
        instantiation that writes the record afresh. Writing it up front recorded a `config`
        edit as applied for a revision a cancellation then interrupted, and the next round
        diffed the identical tree as unchanged.

        **The hook runs only on an ACTIVE fiber, and a non-ACTIVE one goes straight to
        `revise`.** "Apply this payload in place" presupposes an episode to apply it to: a
        failed or administratively stopped entry has none, its `fiber.committed` is `None`, and
        a hook that reads a declared key off `fiber.ctx` — which `group`'s own does, for the
        loader it is given at `_LOADER` — raises `InactiveAccess` out of Algorithm 6 rather
        than answering `True` or `False`. That raise would leave `apply` as the method a
        configuration edit crashes, where §4.4 (paper line 2912) makes the revision composite
        failure's **only** exit; so the state test is here and the composite is what runs.
        """
        async with self._changing:
            await self._apply_config(entry, config)

    async def _apply_config(self, entry: Entry, config: Any, /) -> None:
        """`apply_config`, for a caller already holding the loader's lock."""
        if not self._update_in_place(entry.id, config):
            await self._revise(dataclasses.replace(entry, config=config))

    def _takes_config_in_place(self, record: _Record, /) -> bool:
        """Whether the entry has an episode and a hook to hand a new payload to."""
        live = record.fiber.state is FiberState.ACTIVE
        return live and record.component.update is not None and record.cell is not None

    def _update_in_place(self, entry_id: str, config: Any, /) -> bool:
        """Hand `config` to the entry's `update` hook: `True` where the hook applied it."""
        record = self._record_for(entry_id)
        hook, cell = record.component.update, record.cell
        if not self._takes_config_in_place(record) or hook is None or cell is None:
            return False
        previous = cell.payload
        cell.payload = config
        try:
            applied = hook(record.fiber.ctx, previous, config)
        except BaseException:
            cell.payload = previous  # or the retry is handed `old == new`
            raise
        if applied:
            record.entry = dataclasses.replace(record.entry, config=config)
        return applied

    async def disable(self, entry: Entry, /) -> None:
        """**§5.2.1's `disabled` change**, set: `fiber.retire()` and nothing else.

        §4.4 Configuration states it outright, "disabling is an O-Retire" — then an
        `await fiber` so the caller sees the deactivation finished.

        The row stays in the registry, retired and INACTIVE. That is Lemma 62(2)'s vestigial
        entry, and it is `enable`'s revision composite that removes it: an O-Remove here would
        be a second rule the paper does not put in this dispatch, and would make the entry's
        own `fiber_of` answer a fiber the registry no longer holds.

        **The record's entry is written after the deactivation, not before it** (§11.8): the
        retirement is what realizes the flag, and a write ahead of the `await` recorded the
        entry as disabled for a round a cancellation interrupted — leaving the next round
        nothing to diff. `retire` is monotone and this member is idempotent, so the repeat the
        re-diff issues is a second `await` on a fiber already out of service.
        """
        record = self._record_for(entry.id)
        if not record.fiber.retired:
            record.fiber.retire()
        await record.fiber
        record.entry = dataclasses.replace(record.entry, disabled=entry.disabled)

    async def enable(self, entry: Entry, /) -> None:
        """**§5.2.1's `disabled` change**, cleared: `revise`, **not** an un-retire.

        Paper lines 2955-2957 give the two reasons a rule writing `τ` back to ⊥ is refused
        (Theorem 80 rests on a retired fiber staying retired, Lemma 59(5); and Definition 53
        reads no parent pointer, so an un-retired fiber "would activate with its creator
        gone"), and the paper's own implementation note is that "re-enabling an entry
        instantiates a fresh fiber, the entry being the identity that survives revision".

        **An entry that was never brought up has no record, and that is this member's other
        half.** A `disabled` entry is skipped at creation (line 3423), so an entry born
        disabled declares no fiber and holds no record at all; clearing its flag is then an
        instantiation rather than a revision, and both spellings answer to the one name §1.11's
        dispatch gives the `enable` change. Routing the no-record case through `revise` instead
        is what made `enable` raise "this loader holds no entry" for the one configuration edit
        it exists to serve.
        """
        async with self._changing:
            await self._enable(entry)

    async def _enable(self, entry: Entry, /) -> None:
        """`enable`, for a caller already holding the loader's lock."""
        if entry.id in self._records:
            await self._revise(entry)
            return
        self._vacate()
        self._instantiate(entry, self._ctx)

    def release_realm(self, name: str, /) -> None:
        """Drop a shared realm whose reference count has reached zero (paper lines 3430-3431).

        The store slot is asserted empty first. It must be — the provider's own deactivation
        withdrew the binding (Corollary 69) — so a non-empty slot means a realm is being
        released while a fiber still holds a binding in it, and dropping the `Realm` atom then
        would strand that binding at a realm nothing can name again.
        """
        if self._shared_refs[name]:
            raise CordisError(
                f"the realm {name!r} is still named by {self._shared_refs[name]} entr"
                f"{'y' if self._shared_refs[name] == 1 else 'ies'}, and lines 3430-3431 "
                "discard a realm once no entry names it. Remove or reassign those entries "
                "first; the loader releases it itself when the last one goes."
            )
        realm = self._shared.pop(name, None)
        if realm is None:
            self._shared_refs.pop(name, None)
            return
        held = self._runtime.store.get(realm)
        if held is not None:
            self._shared[name] = realm
            raise CordisError(
                f"the realm {name!r} ({realm!r}) still holds the binding at "
                f"{held.key.name!r} installed by #{held.fiber.uid} ({held.fiber.name!r}), so "
                "it cannot be released: Corollary 69 puts a departing fiber's contribution at "
                "nothing, and an occupied slot means that fiber has not finished deactivating. "
                "Await the entry's retirement first."
            )
        self._shared_refs.pop(name, None)

    async def patch_isolation(self, entry: Entry, realms: Realms, /) -> None:
        """**Algorithm 7**, behind O-Insert's premise.

        A reassignment that would move a provision onto a `(key, realm)` pair another row
        claims is refused with `ProvisionConflict` before anything is written (§11.26):
        Algorithm 7 rewrites `p_n` in place, so nothing else would check it.
        """
        async with self._changing:
            record = self._record_for(entry.id)
            moving = frozendict({record.fiber.uid: self._provided_after(record, realms)})
            refused = self._conflict(record, moving)
            if refused is not None:
                raise refused
            patch = self._redirect(entry, realms)
            if patch is None:
                return
            try:
                await self._leave(record.fiber)
            finally:
                self._runtime.refresh(record.fiber)  # §11.8: even where the unload half raises
            await self._arrive(entry, patch)

    def _redirect(self, entry: Entry, realms: Realms, /) -> IsolationPatch | None:
        """**Algorithm 7's shell, up to the unload half of Line 9**: plan → write the per-key tags
        (Line 6) → re-plan → write `ρ'` (Line 8) → take the entry out of service. `_leave` waits
        for that, and `_arrive` does the rest: the reload, the splice and one batched
        `notify(ctx, Δ, affected)`. `None` is a reassignment that moves no key and is done.

        All tags and diffs for every `k ∈ Δ` are computed **before** the realm table is swapped
        and the transition driven; the splice and the single `notify` happen **after**. One
        transition and one notification round per reassignment, however many keys moved.

        **Two things this method owes that its signature cannot carry** (§2.7; also written
        into `composition.plan_isolation`'s own docstring):

        1. *The two planning passes.* Line 6's tag write precedes Line 7's provider read, and
           that order is the mechanism — a delimiter is inherited, so a provider derived from
           the entry's context reads the tag Line 6 just wrote, which is the whole of
           `d₁ = d₂` (eq. 64). `plan_isolation` is pure and cannot perform Line 6. So: plan
           once with an empty `tags` to learn `Δ` and draw a tag per key; perform Line 6 with
           `runtime.rewrite_context(entry.ctx, tags=...)`; plan again passing those tags, and
           use *that* patch.
        2. *One read-modify-write for the splices.* `plan_splice` tests every move against the
           pre-splice store, so two keys of `Δ` moving to one realm each pass
           `move.new not in store`; apply them sequentially and the second clobbers the first
           (`Store` is keyed by realm alone). Apply the tuple as one transaction and skip a
           move whose destination an earlier splice of the same batch filled, which is Line
           12's `not store[s₂]` read against the store the splice is building.

        **It is a shorter route, not the semantics** (OD-12): it rewrites `d_n`/`p_n` on a live
        fiber, which a per-step Lemma 59 check over this path is specified to fail, so it is
        exempt from that check and tested at its endpoint against `revise`.

        Line 9 is read as OD-12(a), a **full unload-then-reload of the same fiber** driven to
        completion, which is why the splice loop is usually a no-op in this port: the unload
        withdraws the binding from `s₁` through the inverse that installed it, and the reload
        re-runs `apply` against the already-written `ρ'`, so the provider reinstalls at `s₂`
        itself. The loop stays because Lines 12-14's condition is the paper's and the cases it
        covers — a provider that does not reinstall — are the ones the plan is computed for.

        Line 9 is taken out of service with `divert(⊥)`, through L-Leave: `refresh` would not,
        since `fiber.target` is keyed by provider uid and a reassignment of the entry's *own*
        realms does not change it, so Line 3's guard would return early and no transition would
        happen at all (OD-12). The fiber is **not** retired: `τ` stays ⊥ so the reload's
        `target_view` can answer non-⊥.
        """
        record = self._record_for(entry.id)
        frame = record.frame
        named = frozenset(record.realms) | frozenset(realms)
        current = frame.realms(named)
        # ρ' **resolved**, and only as the planning argument. Line 2's `ρ ← entry.ctx[@@isolate]`
        # is a read of the entry's context, which in this overlay model means the table the
        # *frame* resolves — so both sides of Line 4's comparison have to be resolved tables or
        # Δ is computed against two different functions. `realms` is only the entry's own
        # overlay, and `realm_of` answers `key.own_realm` for every key it does not name, so an
        # edit that drops the entry's own selector for a key an **ancestor** isolates reported
        # a move to `key.own_realm` — a realm no context in the composition resolves. Lines
        # 10-14 then spliced the live binding there and Line 17 filtered against that wrong
        # `s₂`, leaving a provider ACTIVE at an unreachable realm and its dependents INACTIVE
        # for good, with the composition quiet. `record.on` is the context `frame` was derived
        # from, so `on.realms(named)` is exactly what `frame` resolves for a key its own
        # overlay stops naming.
        inherited = record.on.realms(named)
        resolved_new = frozendict({key: realms.get(key, inherited[key]) for key in named})
        store = self._runtime.store
        # Pass 1 (Lines 4-5): Δ, and one fresh tag per key of it.
        drawn = plan_isolation(current, resolved_new, frozendict(), store, _fresh_tag)
        if not drawn.delta:
            # Lines 6-14 are a loop over Δ and Line 18 notifies `Δ`, so an `isolate` edit that
            # moves no key at all is zero transitions and zero notifications — the same ruling
            # `test_reorder_is_inert` pins one level up. `isolate` is per key with three
            # selectors (OD-8) and only two of them name a realm, so `{"db": false}` → `{}` is
            # a reconcilable edit whose ρ' equals ρ; driving Line 9's unload-then-reload for it
            # would reload a provider the paper's own `Δ` never selected. ρ' is still written,
            # because the entry's own overlay is what `realms` now is.
            self._runtime.rewrite_context(frame, realms=realms)
            record.realms = realms
            record.entry = dataclasses.replace(record.entry, isolate=entry.isolate)
            return None
        tags = frozendict({key: move.entry_tag for key, move in drawn.diff.items()})
        # Line 6, in place on the frame, so every context already derived from it inherits the
        # tag (eq. 64). The record's own copy is re-sent because `rewrite` replaces an overlay.
        record.tags = frozendict({**record.tags, **tags})
        self._runtime.rewrite_context(frame, tags=record.tags)
        # Pass 2 (Line 7): the provider's delimiter, read after the write that it is compared to.
        patch = plan_isolation(current, resolved_new, tags, store, _fresh_tag)
        # Line 8 writes the **bare** overlay, never `resolved_new`: writing the resolved table
        # onto the frame would freeze the ancestor's current realm into the entry's own overlay
        # and a later `rewrite` on the ancestor would stop reaching this frame, which destroys
        # eq. 64 — the mechanism §1.4 and §2.7(3) rest on. Same for `record.realms`.
        self._runtime.rewrite_context(frame, realms=realms)  # Line 8
        record.realms = realms
        self._runtime.divert(record.fiber, NoTarget)  # Line 9, per OD-12(a)
        return patch

    async def _arrive(self, entry: Entry, patch: IsolationPatch, /) -> None:
        """The reload half of Line 9, then Lines 10-18.

        Only a binding the entry's own fiber, or one beneath it, installed is spliced: `d₂` was
        read off the provider before it left, and by now the old slot may hold the binding of
        another entry this round moved there.
        """
        record = self._record_for(entry.id)
        self._runtime.refresh(record.fiber)
        await record.fiber
        own = frozenset(row.uid for row in (record.fiber, *_descendants(self._runtime, record.fiber)))
        store = self._runtime.store
        self._splice(  # Lines 10-14
            tuple(s for s in plan_splice(patch, store) if store[s.old].fiber.uid in own)
        )
        self._runtime.notify(record.frame, patch.delta, affected(patch))  # Line 18
        # The reassignment is realized **here**, and `_realized` is what reads it (§11.8): a
        # write at the top of this method recorded the new `isolate` as applied even where a
        # cancellation inside Line 9 left the entry out of service, so the next round diffed the
        # identical tree as unchanged and the entry stayed down.
        record.entry = dataclasses.replace(record.entry, isolate=entry.isolate)

    async def revise(self, entry: Entry, /) -> None:
        """§4.4 Configuration's **composite, and the semantics of every revision**.

        `fiber.retire()` → `await fiber` so the lifecycle rules deactivate it →
        **`runtime.remove(fiber)` for the entry's own fibers, children before parent** →
        reinsert at the same entry id with a **fresh** `Fiber`. The removal step is a real call
        to a real member: without it the retired row keeps its provision claim,
        `plan_insert` refuses the reinsertion with `ProvisionConflict` (Lemma 62(2)), and this
        composite — failure's only exit — could never complete for any component that provides
        a key. Because a failed fiber's `θ` is `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` (R-G), it is reachable for a
        failed entry.

        It is reinstantiated **on the context the entry was instantiated on**, not on the
        loader's: a group's child is revised back under its group, which is what keeps `π` and
        the retirement cascade the same across a revision.

        **A revision of a `disabled` entry ends at the retirement**, because a disabled entry
        declares no fiber (line 3423) and the composite's second half is "reinsert *the entry*",
        not "reinsert regardless". This is reachable and not hypothetical:
        `composition.reconcile_entry` short-circuits a `url` change to `("rebuild",)` **alone**
        (paper line 3413), so one edit that both repoints a url and sets `disabled` reaches
        `revise` with the flag set and nothing else to tell it.
        """
        async with self._changing:
            await self._revise(entry)

    async def _revise(self, entry: Entry, /) -> None:
        """`revise`, for a caller already holding the loader's lock."""
        record = self._record_for(entry.id)
        on = record.on
        await self._retract(entry.id)
        if entry.disabled:
            return
        self._instantiate(entry, on)

    async def swap(self, entries: Sequence[Entry], restore: Callable[[], None], /) -> None:
        """**Algorithm 10 Lines 3-12**: give each entry a fresh fiber where it stands, all or none.

        `hmr.reload_modules` calls it with the caches already invalidated, and `restore` is its
        Line 8. Each old fiber is retired, awaited and removed before its url is resolved again
        and instantiated **on the context the old one was instantiated on**, so a group's child
        stays its group's, on the way forward and on the way back (§11.29).

        An entry is swapped only if a fiber of it is in service: a `disabled` or retired one, or
        an id this loader does not hold, has nothing to swap and must not be brought up. One
        beneath another of the batch goes with it, being loaded again by its parent.

        On a raise, `restore()` runs and **every** one of them is rebuilt, the ones that swapped
        included (line 3578). The rollback is total over the batch and the error that propagates
        is the reload's own, with any rebuild's failure chained to it as a `RecoveryFailed`. A
        `BaseException` is not rolled back: each step of a rollback is an `await`, which a
        cancelled task cannot take.
        """
        async with self._changing:
            running = {
                entry.id: (entry, record)
                for entry in entries
                if not entry.disabled
                and (record := self._records.get(entry.id)) is not None
                and not record.fiber.retired
            }
            outermost = self._outermost({entry_id: record for entry_id, (_entry, record) in running.items()})
            places = tuple((running[entry_id][0], running[entry_id][1].on) for entry_id in outermost)
            try:
                self._let_go(outermost)
                for entry, on in places:  # Lines 4-6
                    await self._retract(entry.id)
                    self._instantiate(entry, on)
            except Exception as error:  # Line 7
                restore()  # Line 8
                self._let_go(outermost)
                failures: list[BaseException] = []
                for entry, on in places:  # Lines 9-11
                    try:
                        await self._retract(entry.id)
                        self._instantiate(entry, on)
                    except Exception as exc:  # noqa: PERF203 - the rollback is per entry, by §2.9
                        failures.append(exc)
                if failures:
                    raise error from RecoveryFailed(
                        f"{len(failures)} of {len(places)} stale entries could not be rebuilt "
                        "from the restored caches, so the reload is neither applied nor undone "
                        "and those entries declare no fiber. The reload itself failed for the "
                        "reason chained to this error; fix that first, and make each entry's url "
                        "re-importable from the sources that were on disk before the batch.",
                        failures,
                    )
                raise  # Line 12
            finally:
                self._outgoing = frozenset()
                self._vacate()

    # -- the private half -------------------------------------------------------------------

    def _realized(self) -> dict[str, Entry]:
        """Each held id at **the entry value its record was realized with** — what
        `composition.applied_after` diffs and records against (§11.8).

        A record's `entry` is written by the member that realized it, after the work: the
        instantiation for a creation, the `update` hook's own `True` for a `config` applied in
        place, the retirement for a `disable`, the end of Algorithm 7's shell for a `realms`
        reassignment. So an arm of a round that raised or was cancelled part way leaves the id
        held at the value it was *already* at, and the next round diffs the edit again instead of
        recording an update that never happened.
        """
        return {
            entry_id: record.entry
            for entry_id, record in self._records.items()
            if record.on is self._ctx  # a group's child is its group's to record (§11.26)
        }

    def _departing(self, places: Mapping[str, Mapping[str | None, Entry]], /) -> tuple[str, ...]:
        """The held ids whose fiber the new configuration has no use for, where it stands.

        Removed, moved to another group (or to or from none), disabled, repointed, a group's
        child reassigned, or a group's child with a new `config` and no episode or hook to take
        it: each releases a claim that the round's creations may need, and a group's `update`
        hook cannot wait for a release (§11.26). `places` is `_places` of the
        new tree. A row the configuration did not put where it is - `include`'s own, which
        come from its file, or one a direct `enable` mounted - is left alone.
        """
        owners = {record.fiber.uid: entry_id for entry_id, record in self._records.items()}
        top = frozenset(entry.id for entries in self._applied.values() for entry in entries)
        named = _places(self._applied)
        departing: list[str] = []
        for entry_id, record in self._records.items():
            group_id = owners.get(record.fiber.parent.fiber.uid)
            wanted = places.get(entry_id)
            if group_id is None and entry_id not in top:
                if wanted is None and entry_id in named:
                    departing.append(entry_id)
                continue
            if group_id is not None and self._records[group_id].component.apply is not _group_apply:
                continue
            entry = None if wanted is None else wanted.get(group_id)
            # Against what the configuration last said, not what the record holds: a member
            # called directly leaves a child's group with nothing to re-graft it from.
            before = named.get(entry_id, {}).get(group_id)
            if (
                entry is None
                or entry.disabled
                or before is not None
                and (
                    before.url != entry.url
                    or (group_id is not None and before.isolate != entry.isolate)
                    or (
                        group_id is not None
                        and before.config != entry.config
                        and not self._takes_config_in_place(record)
                    )
                )
            ):
                departing.append(entry_id)
        return tuple(departing)

    def _recomposed(self, updates: list[tuple[Entry, tuple[Change, ...]]], /) -> tuple[str, ...]:
        """The entries whose edit is already known to take §4.4's composite, so that its release
        half goes in phase 1.

        A new configuration for a component with no `update` hook: under it the component may no
        longer instantiate a row it did, and that row's claim may be another's now. A
        reassignment Algorithm 7 cannot carry: with a new configuration too (in place, it would
        run once in the new realm with the old payload), of an entry that failed (the same fiber
        is never tried again), or of a `group` or `include`, whose children's claims move with it
        and only when they are instantiated again.
        """
        found: list[str] = []
        for entry, changes in updates:
            record = self._records.get(entry.id)
            if record is None:
                continue
            reconfigured, reassigned = "config" in changes, "realms" in changes
            hookless = reconfigured and record.component.update is None
            uncarried = reassigned and (
                reconfigured or record.fiber.outcome is not None or _LOADER in record.component.inject
            )
            if hookless or uncarried:
                found.append(entry.id)
        return tuple(found)

    def _refused_moves(self, updates: list[tuple[Entry, tuple[Change, ...]]], /) -> tuple[str, ...]:
        """The reassigned entries O-Insert's premise refuses where they are going.

        They are read all at once, each at its new realms, so two entries exchanging realms are
        both allowed. A refused one takes the composite, which raises the `ProvisionConflict`
        a load of the new configuration would.
        """
        movers: list[_Record] = []
        moving: dict[Uid, Realms] = {}
        for entry, changes in updates:
            record = self._records.get(entry.id)
            if record is None or "realms" not in changes:
                continue
            try:
                isolate, _intercepts = resolve_names(entry, self._keys.get)
            except UnknownKey:
                continue  # the entry's own arm of the round raises it
            movers.append(record)
            moving[record.fiber.uid] = self._provided_after(record, self._realms_for_entry(entry, isolate))
        return tuple(record.entry.id for record in movers if self._conflict(record, moving) is not None)

    def _provided_after(self, record: _Record, realms: Realms, /) -> Realms:
        """The realms an entry's fiber would provide at, with `realms` as the entry's overlay."""
        inherited = record.on.realms(record.fiber.provide)
        return frozendict({key: realms.get(key, inherited[key]) for key in record.fiber.provide})

    def _conflict(self, record: _Record, moving: Mapping[Uid, Realms], /) -> ProvisionConflict | None:
        """O-Insert's `∀m. p ∩ p_m = ∅` for the keys one reassignment moves.

        `moving` holds the new realms of every fiber being reassigned, this one's among them.
        """
        fiber = record.fiber
        new = moving[fiber.uid]
        current = record.frame.realms(fiber.provide)
        moved = frozenset(key for key in fiber.provide if new[key] != current[key])
        rows: dict[Uid, FiberLike] = {row.uid: row for row in self._runtime.rows()}
        for other in self._records.values():  # one whose O-Insert is still armed claims too
            if not other.fiber.retired and other.fiber.outcome is None:
                rows.setdefault(other.fiber.uid, other.fiber)
        for own in (fiber, *_descendants(self._runtime, fiber)):
            rows.pop(own.uid, None)
        claims = tuple(
            Claim(
                uid=uid,
                provide=row.provide,
                realms=moving[uid] if uid in moving else row.ctx.realms(row.provide),
            )
            for uid, row in rows.items()
        )
        refused = plan_insert(moved, new, claims)
        if refused is None:
            return None
        holder = next(row for uid, row in rows.items() if uid == refused.holder)
        return ProvisionConflict(refused.key, refused.realm, holder, fiber)

    def _outermost(self, held: Mapping[str, _Record], /) -> tuple[str, ...]:
        """The ids of `held` that sit beneath no other of them, in order."""
        leaving = frozenset(record.fiber.uid for record in held.values())
        outermost: list[str] = []
        for entry_id, record in held.items():
            fiber: FiberLike = record.fiber
            while fiber is not self._ctx.fiber:
                fiber = fiber.parent.fiber
                if fiber.uid in leaving:
                    break
            else:
                outermost.append(entry_id)
        return tuple(outermost)

    def _let_go(self, entry_ids: tuple[str, ...], /) -> None:
        """Stop counting these entries' fibers, and all beneath them, as declaring their keys.

        For a batch about to replace them all: until its own turn comes, an old fiber would
        otherwise refuse the new `Key` object the ones swapped ahead of it were loaded with.
        """
        held = [self._records[entry_id].fiber for entry_id in entry_ids if entry_id in self._records]
        self._outgoing = frozenset(
            row.uid for fiber in held for row in (fiber, *_descendants(self._runtime, fiber))
        )
        self._vacate()

    def _vacate(self) -> None:
        """Let another `Key` object take each name no fiber in service declares (§11.28).

        A module imported again makes its keys again, and the object the index holds then names
        a store slot nothing uses. A retired fiber never runs again, so it holds no name; a
        record's fiber counts before its row is inserted.
        """
        fibers: list[FiberLike] = [*self._runtime.rows(), *(r.fiber for r in self._records.values())]
        declared = {
            key.name
            for fiber in fibers
            if not fiber.retired and fiber.uid not in self._outgoing
            for key in (*fiber.inject, *fiber.provide)
        }
        self._vacant = self._keys.keys() - declared

    async def _retract_all(self, entry_ids: tuple[str, ...], /) -> None:
        """Retract several entries at once. One that sits beneath another of them goes with it."""
        held = {entry_id: self._records[entry_id] for entry_id in entry_ids if entry_id in self._records}
        outermost = self._outermost(held)
        if outermost:
            _first_raise(
                await asyncio.gather(
                    *(self._retract(entry_id) for entry_id in outermost), return_exceptions=True
                )
            )

    def _record_for(self, entry_id: str, /) -> _Record:
        """The record an entry id names, or a `CordisError` saying which ids there are."""
        record = self._records.get(entry_id)
        if record is None:
            known = ", ".join(sorted(self._records)) or "none"
            raise CordisError(
                f"this loader holds no entry {entry_id!r}, so there is nothing to reconcile. "
                f"The ids it holds are: {known}. An entry reaches the loader through "
                "`apply`, a group's child list, or an `include`d subtree."
            )
        return record

    def _index(self, entry: Entry, /) -> Component[Any]:
        """Load the entry's component and index the keys it declares, by name.

        It recurses into a `group`-shaped `config`, so a group entry's own `isolate` may name a
        key only its children declare — `resolve_names` is total over the entry's named keys
        and raises `UnknownKey` otherwise, and the group's children are not loaded until its
        own `apply` runs.

        Two `Key` objects of one name are refused here, which is `cordis.keys`' own rule:
        equality is by `name` while `own_realm` is drawn per object, so a second `Key("db")`
        compares equal to the first and still resolves to a second store slot. `Loader.keys` is
        what the module docstring there calls "one `Key` object per name, shared". A name
        `_vacate` found undeclared takes the new object (§11.28).
        """
        loaded = self._resolver.load(entry.url)
        for key in (*loaded.inject, *loaded.provide):
            held = self._keys.get(key.name)
            if held is not None and held is not key and key.name not in self._vacant:
                raise CordisError(
                    f"two distinct Key objects are named {key.name!r}: {held!r} and {key!r}. "
                    "Key equality is by name while `own_realm` is drawn per object, so the two "
                    "compare equal and resolve to two store slots. Share one Key per name "
                    "(import it from one module) — that is what this index exists to supply."
                )
            self._keys[key.name] = key
            self._vacant.discard(key.name)
        if isinstance(entry.config, tuple):
            for child in entry.config:
                if isinstance(child, Entry):
                    self._index(child)
        return loaded

    def _realms_for_entry(self, entry: Entry, isolate: frozendict[Key[Any, Any], bool | str], /) -> Realms:
        """`ρ` for one entry, through `composition.realms_for` and the loader's realm table.

        The two factories are where lines 3427-3431 live: a local realm is keyed by
        `(entry.id, key)` — tagged by the id, which the entry carries between groups — and a
        shared one by the string, reference-counted per *entry* so an entry naming one realm at
        two keys counts once.
        """

        def local(entry_id: str, key: Key[Any, Any], /) -> Realm:
            slot = (entry_id, key.name)
            found = self._local.get(slot)
            if found is None:
                found = Realm(f"{entry_id}:{key.name}")
                self._local[slot] = found
            return found

        def shared(name: str, /) -> Realm:
            found = self._shared.get(name)
            if found is None:
                found = Realm(name)
                self._shared[name] = found
            return found

        return realms_for(entry, frozenset(isolate), local, shared)

    def _claim_realms(self, entry: Entry, isolate: frozendict[Key[Any, Any], bool | str], /) -> None:
        """Count this entry in, once per shared name it uses."""
        for name in frozenset(value for value in isolate.values() if isinstance(value, str)):
            self._shared_refs[name] += 1

    def _release_realms(
        self, entry_id: str, shared: frozenset[str], local: frozenset[Key[Any, Any]], /
    ) -> None:
        """Count one entry's realm names out and release whatever it was the last namer of.

        It takes the two sets rather than the record, because a reassignment releases the names
        the **old** `isolate` held while the record already carries the new ones — and it does
        so *after* `patch_isolation`, so the old slot is empty by the time `release_realm`
        asserts it (Corollary 69).

        **The two sets are not symmetric, and the caller owes the difference on `local`.** A
        shared name is reference-counted, so a reassignment may hand over the whole old set and
        claim-before-release leaves a surviving name's count where it was. A local realm has no
        count — it is keyed by `(entry.id, key)` and private to that entry by construction — so
        a `pop` here is unconditional, and handing over a key the **new** `isolate` still
        isolates locally would drop the slot the record's own `ρ` still points at: the next
        reassignment would mint a second atom for the same `(entry, key)`, `Δ` would report a
        move between two atoms nothing moved between, and the entry would be unloaded and
        reloaded for it. `_dispatch` therefore passes `held_local - record.local`; a retraction,
        where every realm of the entry does go, passes the whole set.

        **Every name is counted out before any atom is discarded** (§11.9). Releasing inside the
        loop made one refusal abandon the rest of it: `release_realm` refuses a slot the store
        still holds (the cross-entry reassignment of §11.3's residual reaches that), and the
        names after it in an unordered `frozenset` were then never decremented at all — while the
        record had already been rewritten to the new names, so no later retraction could count
        them out and `loader.realms` listed a realm no entry named, which is what that property's
        own docstring says cannot happen. The count is bookkeeping and cannot fail; discarding the
        atom is what the store can refuse, so the two are separated and the refusal is reported
        after every count is in (`_discard_unnamed`).
        """
        for name in shared:
            self._shared_refs[name] -= 1
            if self._shared_refs[name] <= 0:
                self._shared_refs[name] = 0
        for key in local:
            self._local.pop((entry_id, key.name), None)
        self._discard_unnamed()

    def _discard_unnamed(self) -> None:
        """Discard every shared realm no entry names, and report the first refusal afterwards.

        Lines 3430-3431's own rule, read over the whole table rather than over one entry's names
        (§11.9). Two things follow from that, and both are the point:

        - **a release the store refused is retried.** `release_realm` leaves the atom in place
          when its slot is occupied, because dropping it would strand that binding at a realm
          nothing can name again; the occupant is another entry's, so the slot empties when
          *that* entry goes, and this is reached again by its own retraction. Without the retry
          the atom stayed for the life of the loader at a count of zero.
        - **the refusal still reaches the caller.** It is the one signal that a reassignment left
          a binding where the configuration no longer puts it (§11.3's residual), so it is raised
          — once, for the first refusing name — and only after every other name has been dealt
          with.

        A name minted by `_realms_for_entry` for an instantiation that then raised is at a count
        of zero too, and is discarded here for the same reason.
        """
        refused: CordisError | None = None
        for name in sorted(self._shared):  # a copy of the keys: release_realm pops from it
            if self._shared_refs[name]:
                continue
            try:
                self.release_realm(name)
            except CordisError as error:
                refused = error if refused is None else refused
        if refused is not None:
            raise refused

    def _ensure_service(self) -> None:
        """Publish the loader at `_LOADER`, once, for a composition that holds a `group` or an
        `include` (module docstring (2)).

        No await: the binding lands when the armed effect runs, and a fiber declaring `_LOADER`
        waits at its L-Begin until then — which is Theorem 70's "a dependency constrains when a
        fiber activates rather than when its module is fetched" (line 3409), the one ordering
        guarantee that makes this legal with no barrier.
        """
        if self._service is not None:
            return
        fiber = self._ctx.use(_LOADER_SERVICE, self)
        if not isinstance(fiber, Fiber):  # pragma: no cover - Runtime.instantiate builds Fibers
            raise CordisError(f"{fiber!r} is not a cordis Fiber, so the loader cannot drive it")
        self._service = fiber

    def _instantiate(self, entry: Entry, on: Context, loaded: Component[Any] | None = None, /) -> _Record:
        """One entry → one fiber: the frame, its tables, and `ctx.use` (module docstring (1)).

        The order is load → index → resolve the names → bind the realms → derive the frame →
        write `ρ`/`ι` → `use`. Every step before `use` is what Algorithm 4's own premise is
        checked against: `Context.use` reads O-Insert's disjointness at `(key, realm)` pairs
        off the context it is called on, so the frame has to carry `ρ` already.

        `loaded` is the component a caller has **already** indexed, which is what keeps
        `_graft`'s two passes to one `Resolver.load` per url: `load` is the url → component
        mapping a real driver implements with `importlib` (§1.13) and the port must not call it
        twice for one instantiation — a resolver is a lookup this module may not assume is
        memoized, and one that re-executes a module body would hand the second caller a
        different `Component` object than the key index was built from. It is **never** cached
        across calls: HMR's whole mechanism is that a `revise` after a module reload resolves
        the url afresh (§1.14), so the parameter is per call site and there is no table.
        """
        if entry.id in self._records:
            raise CordisError(
                f"this loader already holds an entry {entry.id!r}. An id is Definition 81's "
                "stable identifier and the reconciliation key, and a local realm is tagged by "
                "it alone, so two live entries may not share one."
            )
        if entry.disabled:
            raise CordisError(
                f"entry {entry.id!r} is disabled, so there is no fiber to instantiate. The "
                "loader skips a disabled entry at creation and reaches it through `enable` "
                "(line 3423), which is a revision rather than an un-retire."
            )
        if loaded is None:
            loaded = self._index(entry)
        isolate, intercepts = resolve_names(entry, self._keys.get)
        realms = self._realms_for_entry(entry, isolate)
        if _LOADER in loaded.inject:
            self._ensure_service()
        frame = on.derive_for(on.fiber)
        self._runtime.rewrite_context(frame, realms=realms, intercepts=intercepts)
        # §1.13's one `ConfigCell` per entry, handed to `Context.use` so that
        # `Instantiation.apply_for` is `component.bind_cell(loaded, cell)` and reads the cell at
        # each episode. A component declaring no `update` hook has no cell and is bound with
        # `bind_config`, which is the paper's reading with no deviation at all (§1.5).
        cell = ConfigCell(entry.config) if loaded.update is not None else None
        fiber = frame.use(loaded, cell=cell) if cell is not None else frame.use(loaded, entry.config)
        if not isinstance(fiber, Fiber):  # pragma: no cover - Runtime.instantiate builds Fibers
            raise CordisError(f"{fiber!r} is not a cordis Fiber, so the loader cannot drive it")
        # The claim is counted only once the entry is realized: `use` checks O-Insert's
        # disjointness eagerly and raises `ProvisionConflict` to here, and a claim taken ahead
        # of it would leave a shared realm counted by an entry that has no record, so the last
        # real namer's departure would never reach zero and the realm would never be released.
        self._claim_realms(entry, isolate)
        record = _Record(
            entry=entry,
            component=loaded,
            on=on,
            frame=frame,
            fiber=fiber,
            cell=cell,
            realms=realms,
            tags=frozendict(),
            shared=frozenset(value for value in isolate.values() if isinstance(value, str)),
            local=frozenset(key for key, value in isolate.items() if value is True),
        )
        self._records[entry.id] = record
        return record

    async def _create(self, entry: Entry, /) -> None:
        """`apply`'s create arm: an entry the configuration has gained.

        A disabled entry declares a fiber that is administratively off (line 3423), so nothing
        is instantiated for it and `enable` is what brings it up; the record is the entry's
        own, and a disabled entry has none until then.
        """
        if entry.disabled:
            return
        self._instantiate(entry, self._ctx)

    async def _dispatch(self, entry: Entry, changes: tuple[Change, ...], /) -> None:
        """`reconcile_entry`'s verdict → the one named member per `Change` (§1.11).

        The five members here are `revise`, `apply_metadata`, `apply_config`, `disable` and
        `enable`. The sixth `Change`, `realms`, is the round's own to apply, in two halves
        (`_reconcile`, which takes it out of `changes` for an entry that has a record): a
        `Change` with no member in either place would be a branch of the paper's dispatch the
        port does not implement.
        """
        if entry.id not in self._records:
            # The configuration held this entry already, but `disabled` meant nothing was
            # instantiated for it and it has no record (line 3423). The only change that can
            # apply to it is the one that brings it up, and `enable` is its named member.
            # `enable` is called whatever the round's `changes` are (§11): the two shapes that
            # reach here — an entry born disabled, and an entry whose record a failed `revise`
            # dropped — are the *same* shape (in the applied tree, not in `_records`), so a
            # branch on `changes` cannot tell them apart and silently dropped every edit to the
            # second. `enable` is total over both shapes: the entry that still holds a record takes
            # the revision, the one whose record is gone takes the direct instantiation.
            if not entry.disabled:
                await self._enable(entry)
            return
        for change in changes:
            match change:
                case "rebuild":
                    await self._revise(entry)
                case "metadata":
                    _isolate, intercepts = resolve_names(entry, self._keys.get)
                    self.apply_metadata(entry, intercepts)
                case "config":
                    await self._apply_config(entry, entry.config)
                case "disable":
                    await self.disable(entry)
                case "enable":
                    await self._enable(entry)

    async def _retract(self, entry_id: str, /) -> None:
        """Take one entry out: retire, await, O-Remove children before parent, release.

        This is `revise`'s first half and `apply`'s removal arm, which are the same four steps
        in the same order. The children are the rows the entry's own `ctx.use` calls
        instantiated: each is retired by the inverse Definition 52 installed, and each needs
        its own `await` before its row can be dropped, because a child's unload is a task of
        its own and O-Remove's premise is `θ_n = Inactive`.

        **An id this loader does not hold is not an error here**, and this is the one place
        that is true: a `disabled` entry declares a fiber that is administratively off (line
        3423), so it has no record at all, and removing it from the configuration is a legal
        edit with nothing to take out. `_record_for`'s refusal belongs to `revise` and the
        per-field dispatch, where a missing record means the caller named an entry that was
        never loaded.
        """
        if entry_id not in self._records:
            return
        record = self._record_for(entry_id)
        fiber = record.fiber
        if not fiber.retired:
            fiber.retire()
        await fiber
        await self._drop_subtree(fiber)
        if self._registered(fiber):
            self._runtime.remove(fiber)
        if self._records.get(entry_id) is record:
            del self._records[entry_id]
            self._release_realms(entry_id, record.shared, record.local)
        self._vacate()

    async def _leave(self, fiber: Fiber, /) -> None:
        """Wait for the unload half of Algorithm 7 Line 9, after `_redirect`'s `divert(⊥)`.

        The rows the fiber's old episode instantiated are dropped here, because the new
        episode's `ctx.use` is an O-Insert at the same keys and a retired-but-registered child
        still claims them (Lemma 62(2)).

        **The reload half is issued even where this one does not finish** (§11.8), by the
        `finally` of each caller. The two halves are one composite whose first step is a
        `divert` to ⊥, and a `CancelledError` at this await — a host's `asyncio.timeout` around
        `Loader.apply` is the documented route — used to leave the fiber out of service with
        *nothing left to bring it back*: a provider declares no key, so no notification ever
        reaches it, and ⊥ was both its target and its recorded target, so every later `refresh`
        answered `"none"`. `fiber.outcome` was `None`, `quiet()` was `True` and `settle()`
        returned, so every health signal called the composition settled while the entry and its
        dependents were down for good, and a retry of the identical tree diffed nothing.
        `refresh` is synchronous and the transition it spawns is owned by the runtime rather
        than by the cancelled task, so issuing it in a `finally` suffices: the fiber comes back
        against the `ρ'` Line 8 has already written. It is the `finally`-issued `refresh` of
        `Runtime.reload`'s early return, for that ruling's own reason — a fiber must not be left
        at ⊥ with no rule able to move it. What a cancellation still costs is written down in
        §11.8: the splice, Line 18's notify and the old realm names' count-out do not run.
        """
        await fiber
        await self._drop_subtree(fiber)

    def _registered(self, fiber: FiberLike, /) -> bool:
        """Whether the registry holds this exact row.

        `ctx.use` registers inside the effect callback it armed (§2.4), so an entry retracted
        before that task has run declares a fiber O-Remove has nothing to drop — and
        `Runtime.remove` says so with an error rather than passing.
        """
        return any(row is fiber for row in self._runtime.rows())

    async def _drop_subtree(self, fiber: Fiber, /) -> None:
        """O-Remove every retired row beneath `fiber`, children before parent, **and forget the
        entries they realized**.

        Each row is awaited first: a child is retired by the inverse `ctx.use` installed
        (Definition 52), its unload is a task of its own, and O-Remove's premises are
        `θ_n = Inactive` and `dom(σ_n) = ∅` — both of which that task is what establishes. A
        row still live is left alone, which is what makes this safe to call on a subtree whose
        parent is only being reloaded.

        **They are awaited from the top and removed from the bottom.** A row's inverses are
        what retire the rows it used, so a grandchild read before its parent has unloaded is
        still live, is passed over, and then holds its parent in the registry (`∀m. π_m ≠ n`).

        Dropping the records is not bookkeeping tidiness but the thing that makes a group
        reloadable at all: a group's children *are* entries of this loader, the group's own
        unload destroys their fibers, and its reload re-grafts them — against a record table
        that would otherwise still hold the id and refuse it.
        """
        subtree = _descendants(self._runtime, fiber)
        for child in reversed(subtree):  # `subtree` is children first, so this is parents first
            await child
        for child in subtree:
            if child.retired and child.state is FiberState.INACTIVE and self._registered(child):
                self._runtime.remove(child)
        for entry_id, record in list(self._records.items()):
            if any(record.fiber is row for row in subtree):
                del self._records[entry_id]
                self._release_realms(entry_id, record.shared, record.local)

    def _splice(self, splices: tuple[Splice, ...], /) -> None:
        """Algorithm 7 Lines 10-14 as **one** await-free read-modify-write (§2.7).

        A move whose destination an earlier splice of the same batch filled is skipped, which
        is Line 12's `not store[s₂]` read against the store the splice is actually building;
        `plan_splice` tested every move against the pre-splice store and cannot see it.
        """
        if not splices:
            return
        store = self._runtime.store
        built = dict(store)
        for splice in splices:
            if splice.old not in built or splice.new in built:
                continue
            built[splice.new] = built.pop(splice.old)
        self._runtime.commit(frozendict(built))

    def _graft(self, entries: tuple[Entry, ...], on: Context, /) -> None:
        """Instantiate a child list on one context — `group`'s and `include`'s own loop.

        **Every component of the list is loaded and indexed before any of its entries resolves
        a name**, which is `Loader.apply`'s own discipline one level down and not an
        optimisation: `resolve_names` is total over the names an entry gives and raises
        `UnknownKey` otherwise (§1.11), so a child isolating a key only a *later* sibling's
        component declares — the paper's own `db`-for-the-subgroup example written at the leaf
        instead of at the branch — would otherwise fail on the list's order alone. `apply` gets
        this for free for a group created with it, because `_index` recurses into a
        `group`-shaped config; a group that *gains* children through its `update` hook and an
        `include`d subtree both reach the loader only here.

        A disabled child declares no fiber (line 3423), the same reading `_create` takes. The
        indexing pass's own `Component` is carried into the second pass, so `Resolver.load`
        still runs exactly once per url (`_instantiate`'s `loaded`).
        """
        indexed = {entry.id: self._index(entry) for entry in entries}
        for entry in entries:
            if not entry.disabled:
                self._instantiate(entry, on, indexed[entry.id])

    def _reconcile_group(self, ctx: Context, old: tuple[Entry, ...], new: tuple[Entry, ...], /) -> bool:
        """`group`'s `update` hook: lines 3419-3422's keyed diff over child ids.

        It creates, removes and updates each child where the group stands, and answers `False`
        for what a synchronous hook cannot do, which sends the whole group through `revise`.

        **A child this group holds no fiber for needs no wait.** `apply`'s first phase has
        already retracted every child that is removed, disabled, repointed, reassigned, or
        given a `config` it cannot take in place (`_departing`), so what is left is to
        instantiate the ones the new list still names. A child that does hold one is updated in
        place: its `intercept`, and its `config` through its own `update` hook, which for a
        nested group is this method again. The rest answer `False`: a removal or a
        reassignment handed to `apply_config` directly, which retracted nothing, and a hook
        that declines, as does a child that cannot be instantiated.
        """
        gained: list[Entry] = []
        patched: list[tuple[Entry, tuple[Change, ...]]] = []
        for change in reconcile_children(old, new):
            # A child disabled on both sides declares no fiber, so there is nothing to apply.
            if change.old and change.new and change.old.disabled and change.new.disabled:
                continue
            record = self._records.get(change.id)
            if record is None or record.fiber.parent.fiber is not ctx.fiber:
                if change.new is not None and not change.new.disabled:
                    gained.append(change.new)
                continue
            # A "create" of a child already held was left by an update that raised part way.
            if change.kind != "update" or change.new is None:
                return False
            if not {"metadata", "config"}.issuperset(change.changes):
                return False
            if "config" in change.changes and not self._takes_config_in_place(record):
                return False
            patched.append((change.new, change.changes))
        for entry, changes in patched:
            if "config" in changes and not self._update_in_place(entry.id, entry.config):
                return False
        try:
            self._graft(tuple(gained), ctx)  # index every gained component, then instantiate
        except Exception:
            # Raised from here it would leave the group recording the old list, with a child
            # the round retracted gone for good: reverting the edit would be no change. The
            # rebuild fails the group with it instead, as a load of the new list does.
            return False
        for entry, changes in patched:
            if "metadata" in changes:
                _isolate, intercepts = resolve_names(entry, self._keys.get)
                self.apply_metadata(entry, intercepts)
        return True


# --- the loader's own service, and the two loader-side components --------------------------
# Both components rest on the instantiation primitive of Definition 52 (paper line 3387) and
# reach the loader through `_LOADER`, which the service below publishes with an ordinary
# `ctx.set`. `_LOADER` is private because this module is its only reader: a host that wants to
# inject the loader into a component of its own is a public-surface decision §1.13 does not
# take.

_LOADER: Key[Loader] = Key("cordis:loader")
"""The key the loader publishes itself at, for `group` and `include` to declare."""


def _publish_loader(ctx: Any, config: Loader) -> Effect:
    """`ctx.set(_LOADER, loader)` and nothing else — Definition 19's degenerate embedding.

    It returns `None` rather than yielding: the withdrawal is `set`'s own inverse, already on
    this fiber's accumulator, and a component that also yielded one would unwind it twice.
    """
    ctx.set(_LOADER, config)
    return None


_LOADER_SERVICE: Component[Loader] = Component(
    apply=_publish_loader,
    inject=frozendict(),
    provide=frozenset({_LOADER}),
    name="cordis:loader",
)


def _group_apply(ctx: Any, config: tuple[Entry, ...]) -> Effect:
    """`@cordisjs/group`'s effect function: `ctx.use` per child (paper line 3384).

    Each child is instantiated **on this fiber's own context**, so the group is the child's `π`
    and the child's O-Retire is the inverse `ctx.use` put on this fiber's accumulator — which
    is what makes retiring a group retire its subgroup, with no cascade written here.
    """
    loader: Loader = ctx[_LOADER]
    loader._graft(_entries_of(config), ctx)
    return None


def _group_update(ctx: Any, old: tuple[Entry, ...], new: tuple[Entry, ...]) -> bool:
    """`group`'s `config` hook: the keyed diff of lines 3419-3422, re-entered (§1.13)."""
    loader: Loader = ctx[_LOADER]
    return loader._reconcile_group(ctx, _entries_of(old), _entries_of(new))


group: Component[tuple[Entry, ...]] = Component(
    apply=_group_apply,
    inject=frozendict({_LOADER: None}),
    provide=frozenset(),
    name="cordis:group",
    update=_group_update,
)
"""`@cordisjs/group` — a list of child entries loaded as a subgroup (paper line 3384).

Its `apply` calls `ctx.use` per child, and its `update` hook re-enters
`composition.reconcile_children` on a config update."""


def _include_apply(ctx: Any, config: IncludeConfig) -> Effect:
    """`@cordisjs/include`: read an external configuration and graft its entries in.

    Every entry of the grafted tree — its named sub-configurations included — is instantiated
    on this fiber's context, so the whole subtree is retired with the `include` entry.
    """
    loader: Loader = ctx[_LOADER]
    tree = _tree_of(config, _source_text(config))
    # One `_graft` over the whole subtree, not one per path: the file's named sub-configurations
    # are a record-level grouping, and every component in it must be indexed before any of its
    # entries resolves an `isolate` name (`_graft`'s own docstring).
    grafted = tuple(entry for entries in _flatten(tree).values() for entry in entries)
    loader._graft(grafted, ctx)
    return None


include: Component[IncludeConfig] = Component(
    apply=_include_apply,
    inject=frozendict({_LOADER: None}),
    provide=frozenset(),
    name="cordis:include",
)
"""`@cordisjs/include` — an external configuration grafted in as a nested subtree (line 3385)."""


def read_tree(path: Path, /) -> Tree:
    """File I/O; the pure half is `composition.parse_tree`."""
    return parse_tree(path.read_text(encoding="utf-8"))


async def boot(tree: Tree, *, resolver: Resolver) -> Booted:
    """Bring a runtime up from a configuration.

    It issues the whole configuration and returns; a caller that wants it *loaded* awaits
    `Booted.runtime.settle()` (and `idle()`, since an armed effect iterator is not a counted
    transition — §1.10c). That is line 3399's "a reconciliation is complete once its
    instantiations and retirements have been issued", not a weaker promise.
    """
    runtime = Runtime()
    loader = Loader(runtime.root, resolver=resolver)
    await loader.apply(tree)
    return Booted(runtime=runtime, loader=loader)
