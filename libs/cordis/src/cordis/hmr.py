"""Algorithm 10's shell (DESIGN.md §1.14, paper §5.2.2).

Per paper line 3490 the HMR engine is **an ordinary component** (`@cordisjs/hmr`), not core: it
uses `ctx.use`, the retire path and loader entries with no privileged hook. It ships inside
`libs/cordis` for this phase (OD-11) and depends on nothing the core does not already expose.

`importlib.reload()` is **not** used: it re-executes a module body into its *existing*
namespace object, which gives no fresh component and leaves closures over the old globals.
Evict, then import afresh — which here means letting `Loader.revise` resolve the url again,
because `Resolver.load` is the port's `import(entry.url)` (§1.13(8): the component is "never
cached between calls, because HMR's whole mechanism is that a `revise` after a module reload
resolves the url afresh").

**The swap and its rollback are `Loader.swap`, and that is forced rather than chosen.** §1.14's
transaction row asks for "the old fiber fully awaited through the retire path and then removed with
`Runtime.remove`, children before parent, before its replacement is instantiated", and each
replacement belongs on the context its entry was instantiated on, which only the loader holds:
`ContextLike` carries no `use`, so the `ctx.use` Algorithm 10 Lines 6 and 11 write has no
realization reachable from this module at all. This module owns the caches (Lines 2 and 8); the
loader runs Lines 3-12 over them.

**The transaction's own soundness was closed at the wave-7 integration, outside this module.**
`Loader.swap` moves on once a replacement's `ctx.use` is *armed*; its O-Insert runs later, in
the callback §2.4 re-checks in. A rollback that retired such a replacement before its callback
had run left `_retract` with no row for `Runtime.remove` to drop, and the callback inserted all
the same — a retired, INACTIVE row whose provision claim is Lemma 62(2)'s vestigial entry, which
then refused the rollback's own reinsertion with `ProvisionConflict` and left the entry with no
live provider. `Context.use`'s callback now tests `fiber.retired` ahead of O-Insert's premise and
takes no O-Insert for a fiber already out of service, so line 3578's "undoing the swaps already
made" holds for a component that provides a key.
`test_rollback_reinstalls_the_provision_of_an_entry_that_swapped` is the endpoint;
`..._context.py::test_a_fiber_retired_before_its_own_o_insert_is_never_inserted` is the mechanism.

**One thing this module still cannot do from inside its own files**, recorded rather than worked
around: `hmr`'s own `apply` has no channel to a `Loader`. `group` and `include` reach one through
`loader._LOADER`, which §1.13 rules private and un-injectable, and `HmrConfig` carries no loader
either, so the component cannot drive its own three phases. It ships as the declaration the paper
calls it — "an ordinary component with no privileged hook" — and the phases are driven by whatever
owns the watcher, which is where §2.7 already puts batch formation. §1.14 records this as the
reading rather than leaving it to be re-derived.
"""

import contextlib
import importlib
import importlib.util
import linecache
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import ModuleType

from cordis.component import Component
from cordis.composition import Entry
from cordis.loader import Loader
from cordis.model import ContextLike
from cordis.modules import ReloadPlan, evicts

__all__ = ["Backup", "HmrConfig", "hmr", "invalidate_caches", "reload_modules", "restore_caches"]


@dataclass(frozen=True, slots=True)
class HmrConfig:
    """`hmr`'s payload.

    `roots` are the trees the watcher observes; `externals` is Algorithm 8's `externals` input
    (modules never reloaded); `debounce_ms` is how a batch of watcher events is formed, which
    is outside Algorithms 8-10.
    """

    roots: tuple[Path, ...] = ()
    externals: frozenset[str] = frozenset()
    debounce_ms: int = 100


@dataclass(frozen=True, slots=True)
class Backup:
    """Algorithm 10's rollback record.

    `modules` is every evicted `sys.modules` entry by name; `parents` is what each loaded parent
    package bound under an evicted submodule's leaf name, as `(parent module, leaf name, bound)`,
    because restoring the `sys.modules` key alone leaves the parent's attribute dangling. `bound`
    is usually the submodule itself and need not be: `from pkg.thing import thing` leaves a
    function at `pkg.thing` (§11.30). `kept` is every declined submodule that stays loaded under
    an evicted package, which the package's new module object has to be given (§13.2).

    **Footnote 3's host-specific record and nothing else: there is no component map here, and
    §1.14's third field is gone** (corrected at the wave-7 integration; DESIGN.md §1.14 now
    reads this way). It was specified as "each stale entry's pre-call component object" and was
    unreachable from anything `invalidate_caches(plan)` is handed, so it shipped as a permanently
    empty `frozendict` — a field whose type promised components and whose value never held one.
    What rebuilds an entry on the rollback path is the route line 3578's own sentence names:
    `backup[entry.url]` is "the previous component **whose cache was just restored**", and in
    this port `Resolver.load` *is* `import(entry.url)` (§1.13(8)), so `restore_caches` putting
    the pre-call module objects back is what makes the following re-resolution hand the pre-call
    component out of them. The paper carries the map because its Line 11 wants to avoid a second
    import; here the second import is a `sys.modules` hit on the object `restore_caches` just
    wrote. The one thing the map would buy is independence from that: a `Resolver` that resolved
    a url without consulting `sys.modules` would read the *new* file on disk and "roll back" to
    the new component. Such a resolver is already outside what Algorithm 10 is written against
    — the whole mechanism is evict-then-import, and the forward swap would be just as blind to
    it — so the belt is recorded as the owner's call rather than bought with the two new public
    `Loader` members it needs (a reader for an entry's resolved component, and an instantiation
    from a held one).
    """

    modules: frozendict[str, ModuleType]
    parents: frozendict[str, tuple[ModuleType, str, object]]
    kept: frozendict[str, ModuleType]


def _hmr_apply(ctx: ContextLike, config: HmrConfig) -> None:
    """`@cordisjs/hmr`'s effect function: no privileged hook, and here no effect at all.

    The paper's engine runs its three phases once per batch of watcher events, and both halves
    of that are outside this module: batch formation is the watcher's (§2.7, and `debounce_ms`
    is the knob rather than the mechanism), and the phases themselves are
    `modules.classify_modules` -> `modules.detect_stale` -> `modules.plan_module_reload` ->
    `reload_modules`, which need the live entry list and the `Loader`. A component reaches a
    loader through `loader._LOADER`, which §1.13 keeps private and forbids a host to inject,
    and `HmrConfig` names no loader, so there is no channel from here to the thing the engine
    drives. Answering `None` — the implicit return, since `effects` is not in `hmr`'s §3.1 row
    and the annotation cannot be `Effect` — is Definition 19's degenerate embedding: the fiber
    installs nothing, so its retirement withdraws nothing, which is what "an ordinary component
    with no privileged hook" (line 3490) costs when the hook it would need is the one the
    design withholds.
    """


hmr: Component[HmrConfig] = Component(
    apply=_hmr_apply,
    inject=frozendict(),
    provide=frozenset(),
    name="cordis:hmr",
)
"""`@cordisjs/hmr` — an ordinary component with no privileged hook (paper line 3490).

**It installs nothing: composing it gives no hot replacement** (§13.3). Whoever owns a watcher
calls Algorithms 8-10 itself."""


async def reload_modules(
    ctx: ContextLike, plan: ReloadPlan, entries: Sequence[Entry], loader: Loader, /
) -> None:
    """**Algorithm 10.**

    Named apart from `Runtime.reload` on purpose: the paper reuses `reload` for two unrelated
    things (Algorithm 5's per-fiber transition and Algorithm 10's engine-level transaction).

    Line 2 is `invalidate_caches` and Line 8 `restore_caches`; Lines 3-12 are `Loader.swap`,
    which says which entries of `plan.swap` it takes and what a failure undoes. Two kinds of
    import come first: a submodule a loaded package binds something else over, so that no
    later import binds the submodule there (§11.30), and a package that was evicted around a
    declined submodule, so that the new package object holds it (§13.2). Where one fails
    nothing has been swapped, and restoring the caches is the whole rollback.

    `ctx` is Algorithm 10 Line 1's parameter and §1.14's signature, and nothing here reads it:
    the `ctx.use` of Lines 6 and 11 is the loader's, because `ContextLike` carries no `use` and
    the entry<->fiber binding line 3362 puts on the loader would go stale around any
    instantiation this module made for itself. `entries` is Algorithm 9's full entry list, also
    §1.14's signature; the stale ones are `plan.swap`, in entry order.

    **An inverse must close over what it reverts** (§13.3). Line 2 evicts before any old fiber
    is disposed, so one that imports a reloaded module in its body reaches the new one.

    **A `BaseException` is not rolled back** (§2.9, OD-6). The caches are left evicted too — a
    module that was evicted and never re-imported is loaded afresh by the next `import`, which is
    the state the reload wanted, while putting the pre-call objects back under a half-swapped
    registry would invent an inconsistency the cancellation did not cause.

    **Two overlapping batches are the driver's to serialize, by decision rather than omission**
    (settled at the wave-7 integration; §1.14 records it). Line 2 runs ahead of the loader's
    lock, so the second's `invalidate_caches` could back up a module the first had already
    replaced and its `restore_caches` would then install that one as the "pre-call" object. §2.7
    already puts batch formation with whatever owns the watcher, and a watcher that forms one
    batch at a time is the same component that must await this call before forming the next.
    """
    backup = invalidate_caches(plan)  # Line 2
    try:
        _rebind(backup)
    except Exception:
        restore_caches(backup)
        raise
    await loader.swap(plan.swap, partial(restore_caches, backup))  # Lines 3-12


def _rebind(backup: Backup, /) -> None:
    """Put back on each package what an import after the eviction would not.

    An evicted submodule a loaded package binds another object over is imported and the
    package's binding restored: the package is not executed again, so it keeps what it bound,
    while the first import of the submodule binds the submodule over it. A declined submodule
    under an evicted package is set on the package's new module object: it stayed in
    `sys.modules`, and Python binds a submodule on its package only when it first loads it.
    """
    for name, (parent, leaf, bound) in backup.parents.items():
        if bound is backup.modules[name] or name.rpartition(".")[0] in backup.modules:
            continue
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as error:
            if error.name != name:  # the file itself gone is no failure: nothing will be bound
                raise
        setattr(parent, leaf, bound)
    for name, module in backup.kept.items():
        parent_name, _, leaf = name.rpartition(".")
        try:
            package = importlib.import_module(parent_name)
        except ModuleNotFoundError as error:
            if error.name is None or not f"{parent_name}.".startswith(f"{error.name}."):
                raise  # not the package itself, or one it is in, that has gone
            continue
        if leaf not in vars(package):  # what the new body bound is its own
            setattr(package, leaf, module)


def invalidate_caches(plan: ReloadPlan, /) -> Backup:
    """Algorithm 10 Line 2, footnote 3's host-specific half.

    On CPython, **in this order** (settled at wave 2, §1.14): first `delattr` the leaf from
    every `plan.parents` entry that holds the submodule (import binds a submodule as a parent
    attribute, so deleting the `sys.modules` key alone leaves the stale object reachable; a leaf
    the parent bound to something else is its own binding and stays, §11.30), **then** delete each
    `sys.modules[name]` and every name sharing it as a dotted prefix. The order matters because
    a parent `plan.parents` names may itself be in `plan.evict` — an accepted package together
    with an accepted submodule of it — so clearing attributes after the deletions reaches for a
    module object that is no longer in `sys.modules`.

    `plan.parents` names the parent by its dotted name alone (`frozendict[str, str]`); the leaf
    to remove is `name.rpartition(".")[2]`. A name whose parent is not itself loaded is absent
    from the mapping, there being no parent object to clear an attribute from.

    Then `linecache.checkcache` each backing file, or post-reload tracebacks render pre-edit
    source. `importlib.invalidate_caches()` only when `plan.refresh_finder` — which answers the
    "a file appeared" half of that trigger; a *vanished* file is not derivable from the pure
    plan's arguments and is the watcher's to report (§1.12).

    **And the cached bytecode of each evicted module, which is the cache that decides what
    runs** (§10.4). `linecache` only affects how a traceback renders and
    `importlib.invalidate_caches()` clears finder caches alone; CPython validates a `.pyc`
    against the source's mtime *truncated to whole seconds* and its size, so two saves inside
    one second with the same length — a watcher-driven edit loop, `HmrConfig.debounce_ms`
    defaulting to 100 — re-import the **pre-edit** code and Algorithm 10 reports a successful
    swap of code that did not change. The test fixtures set `sys.dont_write_bytecode`, which a
    library cannot assume of its embedder. `importlib.util.cache_from_source` raises
    `ValueError` for an origin that is not a source path (an extension module, a frozen
    origin), and the unlink itself can fail on a read-only or shared `__pycache__`; both are
    caught, because the module is being re-imported either way and a stale `.pyc` is a hazard,
    not an invariant.

    **A module with no origin is never evicted.** U18's acceptance row says such a module
    "never enters `accepted`", and that is not reachable from here: `accepted` is
    `modules.classify_modules`' output over the `stashed`/`externals` a *watcher* supplies, and
    neither this function nor `reload_modules` computes either. "Never evicted" is the strongest
    form of the row the two files U18 owns can carry, and it is the consequence the row exists
    for. A namespace package's `__spec__.origin` is `None`: there is no file to re-read and no loader
    to re-run, so evicting it would leave a hole the following `import` fills with a *different*
    namespace object, and backing it up would promise a restore of something that was never
    replaced. It is read off the live module's `__spec__` rather than through
    `importlib.util.find_spec(name)` — the same object `find_spec` returned when the module was
    imported, obtained without a fresh finder search and without importing a parent package as a
    side effect of asking.

    Which names go is `modules.evicts`, the test `plan_module_reload` makes, made again here
    because this one is against the live `sys.modules` rather than the `loaded` snapshot that
    function was handed, and so reaches a submodule imported since. A submodule `plan.keep`
    holds is left in `sys.modules` and on the old package object, which is what a restore
    needs, and recorded in `Backup.kept` where its package goes.
    """
    live = sys.modules

    # Pass 1, no mutation: which live modules this plan names, and of those which can actually
    # be re-imported and from what file. `linecache` is keyed by filename, so the origins are
    # collected here and checked below, where the module object is no longer needed. The
    # iteration is over a sorted snapshot of the keys, so a parent sorts ahead of its own
    # submodules and nothing depends on `sys.modules`' insertion order.
    evicting: list[str] = []
    modules: dict[str, ModuleType] = {}
    origins: list[str] = []
    for name in sorted(live):
        if not evicts(name, plan.evict, plan.keep):
            continue
        module = live[name]
        spec = getattr(module, "__spec__", None)
        origin = None if spec is None else spec.origin
        if origin is None:
            continue
        evicting.append(name)
        modules[name] = module
        origins.append(origin)

    # Pass 2, the parent attributes, **before** the deletions: a parent named here may itself be
    # one of the names pass 3 deletes.
    parents: dict[str, tuple[ModuleType, str, object]] = {}
    for name in evicting:
        parent_name = plan.parents.get(name)
        if parent_name is None:
            # A name the re-expansion above found that the plan did not — a submodule imported
            # after `plan_module_reload` read its `loaded` snapshot. Deleting its key while
            # leaving the parent's attribute bound is footnote 3's exact failure, so the parent
            # is derived here rather than left to a timing argument. A top-level name has no
            # parent and nothing to clear.
            parent_name = name.rpartition(".")[0] or None
        if parent_name is None:
            continue
        parent = live.get(parent_name)
        leaf = name.rpartition(".")[2]
        if parent is None or leaf not in vars(parent):  # no module `__getattr__` is run
            continue
        bound = vars(parent)[leaf]
        parents[name] = (parent, leaf, bound)
        if bound is modules[name]:
            delattr(parent, leaf)

    kept: dict[str, ModuleType] = {}
    for parent_name, package in modules.items():
        for leaf, bound in vars(package).items():
            name = f"{parent_name}.{leaf}"
            if name not in modules and bound is live.get(name) and isinstance(bound, ModuleType):
                kept[name] = bound

    # Pass 3, the module objects themselves.
    for name in evicting:
        del live[name]
    for origin in origins:
        linecache.checkcache(origin)
        # `ValueError` for an origin that is not a source path, `OSError` for a `__pycache__`
        # this process may not write: see the docstring. Neither is required for the
        # re-import, which happens either way.
        with contextlib.suppress(OSError, ValueError):
            Path(importlib.util.cache_from_source(origin)).unlink(missing_ok=True)
    if plan.refresh_finder:
        importlib.invalidate_caches()

    return Backup(modules=frozendict(modules), parents=frozendict(parents), kept=frozendict(kept))


def restore_caches(backup: Backup, /) -> None:
    """Algorithm 10 Line 8 — restores the module objects **and** the parent attributes.

    The module objects go back first and the attributes are rebound from the same records, so a
    parent that was itself evicted is in `sys.modules` again before anything is set on it. Each
    `setattr` writes the exact object the parent held, so a restored package is `is`-identical to
    its pre-call self both through `sys.modules` and through its attributes.
    """
    for name, module in backup.modules.items():
        sys.modules[name] = module
    for parent, leaf, bound in backup.parents.values():
        setattr(parent, leaf, bound)
