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

**The swap is `Loader.revise` and the rollback is `Loader.enable`, and that is forced rather
than chosen.** §1.14's transaction row asks for "the old fiber fully awaited through the retire
path and then removed with `Runtime.remove`, children before parent, before its replacement is
instantiated", which is exactly `Loader.revise`'s composite; and `ContextLike` carries no `use`,
so the `ctx.use` Algorithm 10 Lines 6 and 11 write has no realization reachable from this
module at all. The rollback needs the *other* of the two shapes because a `revise` whose
re-resolution raises has already run its retraction: the entry is left with **no record**, which
is the one case `Loader.enable` is total over ("an entry that was never brought up has no
record, and that is this member's other half"), and `revise` refuses by name. So the loop is
`revise` forward, `enable` back.

**The transaction's own soundness was closed at the wave-7 integration, outside this module.**
`Loader.revise` returns once the replacement's `ctx.use` is *armed*; its O-Insert runs later, in
the callback §2.4 re-checks in. A rollback that retired such a replacement before its callback
had run left `_retract` with no row for `Runtime.remove` to drop, and the callback inserted all
the same — a retired, INACTIVE row whose provision claim is Lemma 62(2)'s vestigial entry, which
then refused the rollback's own reinsertion with `ProvisionConflict` and left the entry with no
live provider. `Context.use`'s callback now tests `fiber.retired` ahead of O-Insert's premise and
takes no O-Insert for a fiber already out of service, so line 3578's "undoing the swaps already
made" holds for a component that provides a key.
`test_rollback_reinstalls_the_provision_of_an_entry_that_swapped` is the endpoint;
`..._context.py::test_a_fiber_retired_before_its_own_o_insert_is_never_inserted` is the mechanism.

**Two things this module still cannot do from inside its own files**, recorded rather than worked
around:

1. `hmr`'s own `apply` has no channel to a `Loader`. `group` and `include` reach one through
   `loader._LOADER`, which §1.13 rules private and un-injectable, and `HmrConfig` carries no
   loader either, so the component cannot drive its own three phases. It ships as the
   declaration the paper calls it — "an ordinary component with no privileged hook" — and the
   phases are driven by whatever owns the watcher, which is where §2.7 already puts batch
   formation. §1.14 records this as the reading rather than leaving it to be re-derived.
2. The rollback of **the one entry whose own import failed** re-parents it to the loader if it
   was a group's child, because its record was dropped by the same revision's retraction and
   `Loader.enable`'s no-record arm instantiates on the loader's own context. See
   `reload_modules`. Every entry `Loader.apply` instantiates is top-level and unaffected.
"""

import contextlib
import importlib
import importlib.util
import linecache
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from cordis.component import Component
from cordis.composition import Entry
from cordis.errors import RecoveryFailed
from cordis.loader import Loader
from cordis.model import ContextLike
from cordis.modules import ReloadPlan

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

    `modules` is every evicted `sys.modules` entry by name; `parents` is each cleared
    parent-package attribute as `(parent module, leaf name)`, because restoring the
    `sys.modules` key alone leaves the parent's attribute dangling.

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
    parents: frozendict[str, tuple[ModuleType, str]]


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
"""`@cordisjs/hmr` — an ordinary component with no privileged hook (paper line 3490)."""


async def reload_modules(
    ctx: ContextLike, plan: ReloadPlan, entries: Sequence[Entry], loader: Loader, /
) -> None:
    """**Algorithm 10.**

    Named apart from `Runtime.reload` on purpose: the paper reuses `reload` for two unrelated
    things (Algorithm 5's per-fiber transition and Algorithm 10's engine-level transaction).

    The transaction is Lines 3-12: on any failure, restore the caches and rebuild **every**
    entry in the stale set from its backup — including the ones that already swapped
    successfully earlier in the loop (paper line 3578). All-or-nothing over the batch. Each old
    fiber is **fully awaited** through the retire path and then **removed with
    `Runtime.remove`, children before parent**, before its replacement is instantiated: the
    replacement is an O-Insert at the same keys, so without the removal Lemma 62(2) leaves the
    retired row's provision claim standing and the swap raises `ProvisionConflict`. All three
    of those are `Loader.revise`'s own composite, which is why the swap is one call to it
    rather than a second spelling of it here (§2.8's "the missing `await` is presentational
    economy, not licence to race" is `_retract`'s `await fiber`).

    `ctx` is Algorithm 10 Line 1's parameter and §1.14's signature, and nothing here reads it:
    the `ctx.use` of Lines 6 and 11 is the loader's, because `ContextLike` carries no `use` and
    the entry<->fiber binding line 3362 puts on the loader would go stale around any
    instantiation this module made for itself. `entries` is Algorithm 9's full entry list, also
    §1.14's signature; the stale ones are `plan.swap`, in entry order, which is what Lines 4
    and 9 iterate.

    **`stale_entries` is narrowed to the entries this loader actually realizes, once, before
    the first swap.** Both loops iterate that narrowing rather than `plan.swap` itself, and
    both halves of the narrowing are load-bearing:

    * A **`disabled`** entry declares no fiber at all (line 3423), so it has no swap to make
      and nothing to roll back, and `enable` would refuse it at `_instantiate` — a retraction
      that ran and an instantiation that cannot is the one shape the transaction exists to rule
      out.
    * An entry this loader **holds no record for** is refused by `revise` ("this loader holds
      no entry ...") and *created from nothing* by `enable`, whose no-record arm is an
      instantiation. A rollback that brings up a fiber the call did not take down is the
      opposite of all-or-nothing, so such an entry is not swapped and not rebuilt. It is
      reachable rather than hypothetical: `detect_stale` filters whatever entry list its caller
      hands it against the import graph alone, and nothing in Algorithms 8-10 reads the
      loader's record table. The test is `Loader.fiber_of`, which is line 3362's binding made
      readable (§1.13) and the only public reader of it, and it is taken **before** the loop
      because the forward swap drops each record as it goes.

    **The rollback is total over the batch, and the error that propagates is the original.**
    Every `enable` is attempted even when an earlier one raised: abandoning the rest would
    leave exactly the half-reloaded state Line 12's `throw error` is supposed to be reporting,
    and letting a recovery failure out in place of the import failure would hide the edit the
    developer has to fix. That is §2.9's shape for the same problem one level down — `lifo`
    "continues past a raising inverse and groups the failures as a `RecoveryFailed`" — so the
    collected failures are chained onto the original as its `__cause__`, exactly as `lifo`
    chains its group onto a cancellation.

    **A `BaseException` is not rolled back**, which is §2.9's and OD-6's side: every step of the
    rollback is an `await`, and in a cancelled task each one raises the cancellation again, so
    attempting it would swallow the cancellation and still leave the batch half-restored. The
    caches are left evicted too — a module that was evicted and never re-imported is loaded
    afresh by the next `import`, which is the state the reload wanted, while putting the
    pre-call objects back under a half-swapped registry would invent an inconsistency the
    cancellation did not cause.

    **Two overlapping batches are the driver's to serialize, by decision rather than omission**
    (settled at the wave-7 integration; §1.14 records it). Nothing here holds a lock: two
    concurrent calls would interleave their `sys.modules` mutation and their backups, so the
    second's `invalidate_caches` could back up a module the first had already replaced and its
    `restore_caches` would then install that one as the "pre-call" object. §2.7 already puts
    batch formation with whatever owns the watcher, and a watcher that forms one batch at a time
    is the same component that must await this call before forming the next.
    """
    backup = invalidate_caches(plan)  # Line 2
    swapping = tuple(
        entry for entry in plan.swap if not entry.disabled and loader.fiber_of(entry.id) is not None
    )
    try:  # Line 3
        for entry in swapping:  # Line 4
            await loader.revise(entry)  # Lines 5-6: retire, await, O-Remove, re-resolve, insert
    except Exception as error:  # Line 7
        restore_caches(backup)  # Line 8
        failures: list[BaseException] = []
        for entry in swapping:  # Lines 9-11: every entry, not only the ones that swapped
            # `enable` is the one member total over both shapes the loop can be in: an entry
            # that swapped still holds a record and takes the revision, and the entry whose
            # re-resolution raised has had its record dropped by that same revision's
            # retraction and takes the direct instantiation.
            #
            # **The cost, on the second shape only:** `enable`'s no-record arm instantiates on
            # the *loader's* context, while `revise` reinstantiates "on the context the entry
            # was instantiated on ... which is what keeps `π` and the retirement cascade the
            # same across a revision" (§1.13). So rolling back the one entry whose import
            # failed re-parents it to the loader if it was a group's child: a new `π`, a
            # retirement that no longer cascades from the group, and a frame derived from the
            # loader's realm table rather than the group's. Nothing public closes this — the
            # context the record held is private and `revise` refuses a dropped record by name
            # — and closing it needs a `Loader` member that reinstates an entry on the context
            # it was instantiated on (see the module docstring). A top-level entry, which is
            # every entry `Loader.apply` instantiates itself, is unaffected.
            try:
                await loader.enable(entry)
            except Exception as exc:  # noqa: PERF203 - the rollback is per entry, by §2.9
                failures.append(exc)
        if failures:
            raise error from RecoveryFailed(
                f"{len(failures)} of {len(swapping)} stale entries could not be rebuilt from "
                "the restored caches, so the reload is neither applied nor undone and those "
                "entries declare no fiber. The reload itself failed for the reason chained to "
                "this error; fix that first, and make each entry's url re-importable from the "
                "sources that were on disk before the batch.",
                failures,
            )
        raise  # Line 12


def invalidate_caches(plan: ReloadPlan, /) -> Backup:
    """Algorithm 10 Line 2, footnote 3's host-specific half.

    On CPython, **in this order** (settled at wave 2, §1.14): first `delattr` the leaf from
    every `plan.parents` entry (import binds a submodule as a parent attribute, so deleting the
    `sys.modules` key alone leaves the stale object reachable), **then** delete each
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

    The prefix test is over a name's **dotted** prefixes, **never a bare `startswith`**, which
    would sweep `pkgfoo` for an accepted `pkg` — the same test `plan_module_reload` makes, made
    again here because this one is against the live `sys.modules` rather than the `loaded`
    snapshot that function was handed, and so reaches a submodule imported since.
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
        parts = name.split(".")
        if not any(".".join(parts[: depth + 1]) in plan.evict for depth in range(len(parts))):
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
    parents: dict[str, tuple[ModuleType, str]] = {}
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
        if parent is None or not hasattr(parent, leaf):
            continue
        parents[name] = (parent, leaf)
        delattr(parent, leaf)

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

    return Backup(modules=frozendict(modules), parents=frozendict(parents))


def restore_caches(backup: Backup, /) -> None:
    """Algorithm 10 Line 8 — restores the module objects **and** the parent attributes.

    The module objects go back first and the attributes are rebound from the same records, so a
    parent that was itself evicted is in `sys.modules` again before anything is set on it. Each
    `setattr` writes the exact object `invalidate_caches` cleared, so a restored package is
    `is`-identical to its pre-call self both through `sys.modules` and through its parent.
    """
    for name, module in backup.modules.items():
        sys.modules[name] = module
    for name, (parent, leaf) in backup.parents.items():
        setattr(parent, leaf, backup.modules[name])
