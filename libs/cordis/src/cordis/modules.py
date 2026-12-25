"""HMR's pure half — Algorithms 8 and 9 (DESIGN.md §1.12, paper §5.2.2).

Phase 1's real product is `declined`, the traversal boundary Phase 2 needs. In an **acyclic**
import graph `accepted == stashed` exactly: `pending` is seeded with the *dependencies* of the
stashed files (Algorithm 8 Lines 5-6), so the walk goes away from the change, and Line 10's
test (`get_imports(url) ∩ accepted ≠ ∅`) can only fire on a module that imports a stashed file,
which downward of a stashed file requires a cycle. Upward propagation is Phase 2's entry-rooted
forward walk, which is the correct direction because import edges run importer → imported.

**Do not "fix" `Imports` into a reverse-edge lookup**: it would change Algorithm 8's fixpoint
and its cycle-default.

**One string namespace.** The paper writes "file URLs" for `stashed` and `entry.url`, and
"modules" for what `get_imports` returns; in this port they are the same strings, the names
Algorithm 10 Line 6 re-imports and §1.14 deletes from `sys.modules`. That is what lets
`plan_module_reload` expand `accepted` over dotted prefixes of the live `sys.modules` keys, and
what `loader.Resolver.imports` ("the modules that url directly imports") is typed for.

**Algorithm 8 Line 9's iteration order is fixed to ascending name order here, and that is
load-bearing.** The paper iterates a mathematical set and so admits every order, but the orders
do not agree: a frontier url tested *before* a sibling that would have decided it falls to Line
19 instead, which grows `pending` with its imports, and whatever Line 21 then sweeps up lands in
`declined`. So `declined` — Phase 2's traversal boundary, hence which entries come out stale —
depends on the order. Over a Python `set` that order is not stable across processes (string
hashing is seeded per run), which would make these functions impure in the only sense that
matters: the same arguments, two answers. `sorted` picks one of the paper's own executions and
pins it. It makes classification no *smarter*, only reproducible
(`test_cordis_modules.py::test_classify_modules_fixed_order_is_determinism_not_insight`).
"""

from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from cordis.composition import Entry

__all__ = [
    "Classification",
    "Imports",
    "ReloadPlan",
    "classify_modules",
    "dependencies",
    "detect_stale",
    "evicts",
    "plan_module_reload",
]

type Imports = Callable[[str], frozenset[str]]
"""`get_imports(url)` — "the modules that `url` **directly imports**" (paper line 3493).
**Forward edges only**, never importers."""


@dataclass(frozen=True, slots=True)
class Classification:
    """Algorithm 8's return."""

    accepted: frozenset[str]
    declined: frozenset[str]


@dataclass(frozen=True, slots=True)
class ReloadPlan:
    """Algorithm 10's plan, declared here so U6 and U18 can annotate against it.

    `evict` is every `sys.modules` name to delete, already expanded over dotted prefixes;
    `parents` maps each evicted dotted name to its parent module name, so `invalidate_caches`
    can `delattr` the submodule binding import left on the parent package; `swap` is the stale
    entries in entry order; `refresh_finder` is `True` only when a file appeared or vanished,
    which is the one case `importlib.invalidate_caches()` is needed for.

    `keep` is the declined set, which stays loaded even beneath an evicted package. `restart`
    is every changed module that is also an external: it cannot be hot-replaced, so whoever
    drives the watcher restarts the process (paper lines 3491-3492). The plan evicts none.
    """

    evict: frozenset[str]
    parents: frozendict[str, str]
    swap: tuple[Entry, ...]
    refresh_finder: bool
    keep: frozenset[str] = frozenset()
    restart: frozenset[str] = frozenset()


def classify_modules(
    stashed: frozenset[str], externals: frozenset[str], imports: Imports, /
) -> Classification:
    """**Algorithm 8**, reproduced as written.

    Including Line 19's `else` branch that grows `pending` **without** setting
    `progress ← true`, and Line 21's "anything still undecided, caught in an import cycle,
    defaults to declined" (paper line 3527). Iterates a snapshot of `pending` per pass, since
    Lines 12/16/19 mutate it. (OD-9: reproduce the paper and flag it, rather than counting
    frontier growth as progress.)

    The snapshot is taken in **ascending name order**, which fixes Line 9's unspecified
    iteration order to one of the paper's own executions. Without that this function's
    `declined` varies with the interpreter's string hash seed — see the module docstring.

    **Precondition, not a check**: `stashed` and `externals` are read as disjoint, per the
    paper's own seeding (Line 2's `accepted ← stashed`, Line 3's `declined ← externals`, with
    no intersection taken). A url in both lands in both `accepted` and `declined`; nothing
    here or in `errors.py` guards against it, because Algorithm 8 doesn't.
    """
    accepted = set(stashed)
    declined = set(externals)
    pending: set[str] = set()
    for url in stashed:
        pending |= imports(url) - (accepted | declined)
    while True:
        progress = False
        # a snapshot, because Lines 12/16/19 mutate `pending`; sorted, because Line 9's order
        # changes `declined` and a `set`'s order is not stable across processes
        for url in sorted(pending):
            imported = imports(url)
            if imported & accepted:
                accepted.add(url)
                pending.discard(url)
                progress = True
            elif imported <= declined:
                declined.add(url)
                pending.discard(url)
                progress = True
            else:
                # Line 19: grows the frontier without setting progress — OD-9, as written.
                pending |= imported - (accepted | declined)
        if not progress:
            break
    declined |= pending
    return Classification(accepted=frozenset(accepted), declined=frozenset(declined))


def dependencies(root: str, declined: frozenset[str], imports: Imports, /) -> frozenset[str]:
    """**Algorithm 9 Lines 1-8.**

    Forward reachability that **stops at** `declined` (Line 4), cycle-safe through the visited
    set. Line 4's test is `root`'s own first check, so a declined `root` returns the empty
    tree. Walked with an explicit stack rather than recursion (same reasoning as `effects.lifo`
    for `Accumulator.run`): a deep import chain must not hit the recursion limit.
    """
    deps: set[str] = set()
    stack = [root]
    while stack:
        url = stack.pop()
        if url in deps or url in declined:
            continue
        deps.add(url)
        stack.extend(imports(url))
    return frozenset(deps)


def detect_stale(
    entries: Sequence[Entry], accepted: frozenset[str], declined: frozenset[str], imports: Imports, /
) -> tuple[frozenset[str], tuple[Entry, ...]]:
    """**Algorithm 9 Lines 9-16, iterated to a fixpoint** (OD-10).

    Run the whole pass over `entries`, union every stale entry's tree into `accepted`, and
    repeat until a pass adds no new stale entry. Returns the grown `accepted` (the invalidation
    set Phase 3 evicts) and the stale entries in entry order. This keeps Line 14's cascade —
    paper lines 3551-3552 state it is the point — while removing the literal in/out mutation's
    dependence on enumeration order.

    Staleness is tracked by **position** in `entries`, not by the `Entry` value itself:
    `Entry.config` is typed `Any` and a real configuration's payload need not be hashable, and
    two entries can otherwise compare equal, so a `set[Entry]` would be both a possible
    `TypeError` and a silent collapse of duplicates. Each entry's tree depends only on its own
    `url` and the fixed `declined` boundary, never on `accepted`, so it is computed once and
    reused across passes; only the growing `accepted` membership test is repeated.
    """
    trees = [dependencies(entry.url, declined, imports) for entry in entries]
    grown = set(accepted)
    stale_ix: set[int] = set()
    while True:
        progress = False
        for index, tree in enumerate(trees):
            if index in stale_ix:
                continue
            if tree & grown:
                grown |= tree
                stale_ix.add(index)
                progress = True
        if not progress:
            break
    stale = tuple(entries[index] for index in sorted(stale_ix))
    return frozenset(grown), stale


def evicts(name: str, accepted: frozenset[str], declined: frozenset[str], /) -> bool:
    """Whether a reload evicts the module `name`.

    The nearest of `name` and its dotted prefixes that either set holds decides: an accepted
    package takes its submodules with it, a declined one (Algorithm 9 Line 4's boundary, the
    externals among them) stays loaded, and declined wins where a name is in both. A dotted
    prefix, never a bare `startswith`, which would sweep `pkgfoo` for an accepted `pkg`.
    """
    parts = name.split(".")
    for depth in range(len(parts), 0, -1):
        prefix = ".".join(parts[:depth])
        if prefix in declined:
            return False
        if prefix in accepted:
            return True
    return False


def plan_module_reload(
    accepted: frozenset[str],
    stale: Sequence[Entry],
    loaded: AbstractSet[str],
    /,
    *,
    declined: frozenset[str] = frozenset(),
) -> ReloadPlan:
    """Algorithm 10's decision half.

    Which module names to evict (expanded over dotted prefixes against `loaded`, the live
    `sys.modules` key set handed in as a value so the function stays pure), which parent
    attributes to clear, which entries to swap.

    `evict` is every name in `loaded` that `evicts` takes: itself accepted, or beneath an
    accepted name as a dotted submodule (`"pkg.sub"` beneath accepted `"pkg"`), and not
    declined — intersected with `loaded` by construction, since there is nothing to delete that
    was never imported. Pass `classify_modules`' `declined`: without it an external beneath a
    changed package is executed again.

    `parents` maps each evicted dotted name to its parent module's name, read **only** when
    that parent is itself in `loaded`: with no parent object in `sys.modules`, there is no
    attribute for `invalidate_caches` to `delattr`, so the design's choice here is to name a
    parent only when there is one to clear, rather than hand U18 a name it cannot act on. A
    top-level evicted name (no dot) has no parent and is never a key of `parents`. A parent named
    here **may itself be in `evict`** (an accepted package and its accepted submodule), which is
    a fact about the plan's shape rather than an instruction to its consumer: §1.14 leaves the
    order of its own `delattr` and `del sys.modules[name]` unstated, and a `delattr` run after
    the parent's own key is gone has to reach the parent through `Backup` instead.

    The iteration over `loaded` is unordered on purpose — `evict` is a `frozenset`, so the order
    it is built in cannot be observed — while `pending` in `classify_modules` and `evict` here
    are sorted, because there the order is observable in the result.

    `refresh_finder` answers `True` from `accepted - loaded`: a name classified accepted that
    was never a `sys.modules` key is one that did not exist before this batch, which is
    exactly the "a file appeared" case `importlib.invalidate_caches()` exists for. **A
    vanished file is not detectable from these arguments** — nothing here carries the
    filesystem state needed to tell "renamed away" from "never touched" — so that half of the
    paper's trigger stays with whatever drives the watcher, outside Algorithms 8-10 (§1.12).
    """
    evict = frozenset(name for name in loaded if evicts(name, accepted, declined))
    parents: dict[str, str] = {}
    for name in sorted(evict):  # sorted so `parents`' own key order is reproducible too
        parent, dot, _leaf = name.rpartition(".")
        if dot and parent in loaded:
            parents[name] = parent
    return ReloadPlan(
        evict=evict,
        parents=frozendict(parents),
        swap=tuple(stale),
        refresh_finder=bool(accepted - loaded),
        keep=declined,
        restart=accepted & declined,
    )
