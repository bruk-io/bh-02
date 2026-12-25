"""Algorithm 10: the `sys.modules`/parent-attribute/`linecache` invalidation, the all-or-nothing
rollback over the batch, and each old fiber awaited and **removed** children-before-parent
before its replacement is instantiated.

**Every module this suite reloads is a real file on disk, imported by a real `importlib`-backed
`Resolver`.** `conftest`'s `FakeResolver` answers `load` out of a dict, which cannot model the
one thing Algorithm 10's rollback turns on: paper line 3578 rebuilds each stale entry from
"`backup[entry.url]`, the previous component **whose cache was just restored**", so the backup
reaches the loader *through* `sys.modules` and a resolver that never reads `sys.modules` would
make the rollback look like it worked while testing nothing. `ModuleResolver` below is a real
driver of `loader.Resolver` (§1.13 names `importlib` as the real one), not a double of anything
under test: the component it hands back is the one the interpreter imported from the file the
test wrote.
"""

import asyncio
import importlib
import importlib.util
import linecache
import os
import sys
import textwrap
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from cordis import Component, CordisError, RecoveryFailed, Runtime
from cordis.composition import Entry, Tree
from cordis.hmr import Backup, HmrConfig, hmr, invalidate_caches, reload_modules, restore_caches
from cordis.loader import Loader, boot, group
from cordis.model import FiberState
from cordis.modules import ReloadPlan, classify_modules, detect_stale, plan_module_reload

# -- the real resolver and the files it imports ---------------------------------------------


class ModuleResolver:
    """A real `loader.Resolver` over `importlib`: `load` imports the url and reads `component`.

    `imports` reads the module's own `IMPORTS` attribute, which is what a dynamically tracked
    import graph looks like to Algorithms 8 and 9 (§2.7: the graph is the running system's, not
    an `ast` walk). A url that is not loaded has no edges to report.
    """

    def load(self, url: str) -> Component[Any]:
        """`import(entry.url)` of Algorithm 10 Lines 6 and 11."""
        if url == "cordis:group":
            return group
        module = importlib.import_module(url)
        component = module.component
        if not isinstance(component, Component):
            raise TypeError(f"{url!r} defines no cordis Component at `component`: {component!r}")
        return component

    def imports(self, url: str) -> frozenset[str]:
        """The modules `url` directly imports, forward edges only."""
        module = sys.modules.get(url)
        return frozenset(getattr(module, "IMPORTS", ()))


class CountingResolver(ModuleResolver):
    """A real `ModuleResolver` that declines one url after a given number of further loads.

    `load` still runs the genuine import, so nothing under test is replaced. The one thing this
    adds is the state Algorithm 10's recovery arm has no other way to reach: the *rollback's*
    own `import(entry.url)` raising, which a transient resolver failure (a file the editor is
    still writing, a network url) produces in practice. `allowance` is set by the test
    immediately before the call it means to affect, so the count is independent of how many
    times `Loader.apply` loads a url while booting.
    """

    def __init__(self) -> None:
        self.allowance: dict[str, int] = {}

    def load(self, url: str) -> Component[Any]:
        """Decline `url` once its allowance is spent; otherwise import it for real."""
        left = self.allowance.get(url)
        if left is not None:
            if left <= 0:
                raise RuntimeError(f"this resolver declines {url!r} for now")
            self.allowance[url] = left - 1
        return super().load(url)


_PROBE = '''
    """A component that records its own acquire and release against its payload."""

    from cordis import Component

    VERSION = {version!r}


    def apply(ctx, config):
        config.append(("acquire", VERSION))

        def release():
            config.append(("release", VERSION))

        return release


    component = Component(apply=apply, inject=frozendict(), provide=frozenset(), name="probe")
'''

_KEYS = '''
    """The one `Key` object per name the loader's index insists on, in a module of its own."""

    from cordis import Key

    PROBE = Key("probe:thing")
'''

_PROVIDER = '''
    """A provider whose binding is withdrawn and reinstalled by the reload, with no annotation."""

    from cordis import Component
    from hmr_probe_keys import PROBE

    VERSION = {version!r}
    IMPORTS = frozenset({{"hmr_probe_keys"}})


    def apply(ctx, config):
        config.append(("acquire", VERSION))
        ctx.set(PROBE, VERSION)

        def release():
            config.append(("release", VERSION))

        return release


    component = Component(
        apply=apply,
        inject=frozendict(),
        provide=frozenset({{PROBE}}),
        name="probe:provider",
    )
'''

_CONSUMER = '''
    """A dependent that declares nothing about HMR and re-resolves anyway."""

    from cordis import Component
    from hmr_probe_keys import PROBE

    IMPORTS = frozenset({"hmr_probe_keys"})


    def apply(ctx, config):
        config.append(("resolve", ctx[PROBE]))
        return None


    component = Component(
        apply=apply,
        inject=frozendict({PROBE: None}),
        provide=frozenset(),
        name="probe:consumer",
    )
'''

_BROKEN = '''
    """A file that does not parse, which is paper line 3574's own example of a failed import."""

    def apply(ctx, config:
'''


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An importable directory of throwaway modules, removed from `sys.modules` afterwards.

    `dont_write_bytecode` is set because every test here rewrites a file it has already
    imported: CPython's pyc header records the source mtime in whole seconds, so two versions
    written inside one second with the same length can be served from a stale cache.
    """
    root = tmp_path / "modules"
    root.mkdir()
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.syspath_prepend(str(root))
    before = frozenset(sys.modules)
    try:
        yield root
    finally:
        for name in set(sys.modules) - before:
            del sys.modules[name]
        linecache.clearcache()
        importlib.invalidate_caches()


def _write(root: Path, name: str, source: str) -> Path:
    """Write one module and refresh the finder, so a new file is found and an edit re-read."""
    path = root / f"{name}.py"
    path.write_text(textwrap.dedent(source).lstrip(), encoding="utf-8")
    importlib.invalidate_caches()
    return path


def _plan(accepted: set[str], stale: tuple[Entry, ...]) -> ReloadPlan:
    """Algorithm 10's decision half over the live `sys.modules` key set."""
    return plan_module_reload(frozenset(accepted), stale, frozenset(sys.modules))


async def _edit(loader: Loader, runtime: Runtime, stashed: set[str], entries: tuple[Entry, ...]) -> None:
    """One batch of changed files through all three phases, as a watcher's owner drives them."""
    imports = ModuleResolver().imports
    classified = classify_modules(frozenset(stashed), frozenset(), imports)
    accepted, stale = detect_stale(entries, classified.accepted, classified.declined, imports)
    async with asyncio.timeout(10):
        await reload_modules(
            runtime.root, plan_module_reload(accepted, stale, frozenset(sys.modules)), entries, loader
        )
    await _settle(runtime)


async def _settle(runtime: Runtime) -> None:
    """Drive every issued transition and every armed effect to a standstill, under a bound."""
    async with asyncio.timeout(10):
        await runtime.settle()
        await runtime.idle()


# -- footnote 3: the caches ------------------------------------------------------------------


def test_cache_invalidation_is_complete(workspace: Path) -> None:
    """Submodules, parent attributes and `linecache` are all invalidated, and all restored."""
    package = workspace / "hmr_probe_pack"
    package.mkdir()
    (package / "__init__.py").write_text('VALUE = "pack"\n', encoding="utf-8")
    leaf_path = package / "leaf.py"
    leaf_path.write_text('VALUE = "leaf V1"\n', encoding="utf-8")
    _write(workspace, "hmr_probe_packextra", 'VALUE = "extra"\n')
    importlib.invalidate_caches()

    pack = importlib.import_module("hmr_probe_pack")
    leaf = importlib.import_module("hmr_probe_pack.leaf")
    extra = importlib.import_module("hmr_probe_packextra")
    assert pack.leaf is leaf

    old_line = linecache.getline(str(leaf_path), 1)
    assert "leaf V1" in old_line
    assert str(leaf_path) in linecache.cache

    # The edit that made this a reload at all, so `checkcache` has a reason to drop the entry.
    leaf_path.write_text('VALUE = "leaf V2 (longer than V1 was)"\n', encoding="utf-8")

    plan = _plan({"hmr_probe_pack"}, ())
    assert plan.parents["hmr_probe_pack.leaf"] == "hmr_probe_pack"
    backup: Backup = invalidate_caches(plan)

    # the `sys.modules` keys, the submodule among them
    assert "hmr_probe_pack" not in sys.modules
    assert "hmr_probe_pack.leaf" not in sys.modules
    # a name that merely shares a prefix is not swept: `pkgextra` is not beneath `pkg`
    assert sys.modules["hmr_probe_packextra"] is extra
    # the parent-package attribute, without which the stale leaf stays reachable
    assert not hasattr(pack, "leaf")
    # `linecache`, without which a post-reload traceback renders the pre-edit source
    assert str(leaf_path) not in linecache.cache
    assert "leaf V2" in linecache.getline(str(leaf_path), 1)

    restore_caches(backup)

    assert sys.modules["hmr_probe_pack"] is pack
    assert sys.modules["hmr_probe_pack.leaf"] is leaf
    assert pack.leaf is leaf


def test_the_bytecode_cache_cannot_serve_the_pre_edit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§10.4: `invalidate_caches` removes each evicted module's cached bytecode, so a reload
    cannot re-import the code the edit replaced.

    **This is the one test here that does not take the `workspace` fixture**, and deliberately:
    that fixture sets `sys.dont_write_bytecode`, which is exactly the workaround that hid this.
    cordis is a library and cannot assume its embedder's bytecode policy, so the production
    path is driven with the cache **on**.

    CPython validates a `.pyc` against the source's mtime truncated to whole seconds and its
    size, and neither `linecache.checkcache` (which only decides how a traceback renders) nor
    `importlib.invalidate_caches` (finder caches) defeats it. The collision is forced here with
    `os.utime` and an equal-length edit rather than raced for — two saves inside one second at
    the same length is what a watcher-driven loop with `HmrConfig.debounce_ms` of 100 produces,
    and a test may not depend on landing in the same second by luck. Without the unlink the
    re-import answers `"v1"` and Algorithm 10 reports a successful swap of code that never
    changed.
    """
    root = tmp_path / "modules"
    root.mkdir()
    monkeypatch.setattr(sys, "dont_write_bytecode", False)  # the embedder's default
    monkeypatch.syspath_prepend(str(root))
    before = frozenset(sys.modules)
    try:
        source = root / "hmr_probe_pyc.py"
        source.write_text('VERSION = "v1"\n', encoding="utf-8")
        importlib.invalidate_caches()
        assert importlib.import_module("hmr_probe_pyc").VERSION == "v1"
        cached = Path(importlib.util.cache_from_source(str(source)))
        assert cached.exists()  # the cache this test is about was in fact written

        stamp = source.stat()
        source.write_text('VERSION = "v2"\n', encoding="utf-8")
        os.utime(source, (stamp.st_atime, stamp.st_mtime))
        assert source.stat().st_size == stamp.st_size  # same second, same size

        invalidate_caches(_plan({"hmr_probe_pyc"}, ()))

        assert not cached.exists()
        assert importlib.import_module("hmr_probe_pyc").VERSION == "v2"
    finally:
        for name in set(sys.modules) - before:
            del sys.modules[name]
        linecache.clearcache()
        importlib.invalidate_caches()


def test_a_module_without_an_origin_is_never_evicted(workspace: Path) -> None:
    """A namespace package has no backing file, so it never enters the eviction or the backup."""
    namespace = workspace / "hmr_probe_ns"
    namespace.mkdir()
    (namespace / "mod.py").write_text('VALUE = "ns"\n', encoding="utf-8")
    importlib.invalidate_caches()

    package = importlib.import_module("hmr_probe_ns")
    assert package.__spec__ is not None
    assert package.__spec__.origin is None

    plan = _plan({"hmr_probe_ns"}, ())
    assert "hmr_probe_ns" in plan.evict

    backup = invalidate_caches(plan)

    assert sys.modules["hmr_probe_ns"] is package
    assert "hmr_probe_ns" not in backup.modules


# -- Algorithm 10's swap --------------------------------------------------------------------


async def test_fresh_uid_after_reload(workspace: Path) -> None:
    """A reloaded entry's fiber has a different uid, and runs the component the file now holds."""
    _write(workspace, "hmr_probe_one", _PROBE.format(version="v1"))
    events: list[tuple[str, str]] = []
    entry = Entry(id="one", url="hmr_probe_one", config=events)

    booted = await boot(Tree(entries=(entry,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)

    before = booted.loader.fiber_of("one")
    assert before is not None
    before_uid = before.uid  # read *now*: the swap drops that row with `Runtime.remove`
    assert events == [("acquire", "v1")]

    _write(workspace, "hmr_probe_one", _PROBE.format(version="v2"))
    async with asyncio.timeout(10):
        await reload_modules(booted.runtime.root, _plan({"hmr_probe_one"}, (entry,)), (entry,), booted.loader)
    await _settle(booted.runtime)

    after = booted.loader.fiber_of("one")
    assert after is not None
    assert after.uid != before_uid
    assert after is not before
    assert after.state is FiberState.ACTIVE
    assert events == [("acquire", "v1"), ("release", "v1"), ("acquire", "v2")]

    await booted.runtime.shutdown()


async def test_no_accept_boundaries_needed(workspace: Path) -> None:
    """Every context-mediated effect is reverted and reinstalled, with nothing declared.

    The provider's binding is withdrawn by the retire path and reinstalled by the replacement,
    and the *dependent* — a second entry whose module the reload never touches and which says
    nothing about HMR anywhere — is diverted and re-resolves against the new provider. That is
    §5.2.2's claim: "HMR needs no developer-annotated acceptance boundaries".
    """
    _write(workspace, "hmr_probe_keys", _KEYS)
    _write(workspace, "hmr_probe_provider", _PROVIDER.format(version="v1"))
    _write(workspace, "hmr_probe_consumer", _CONSUMER)
    events: list[tuple[str, str]] = []
    provider = Entry(id="provider", url="hmr_probe_provider", config=events)
    consumer = Entry(id="consumer", url="hmr_probe_consumer", config=events)

    tree = Tree(entries=(provider, consumer), children=frozendict())
    booted = await boot(tree, resolver=ModuleResolver())
    await _settle(booted.runtime)

    assert events == [("acquire", "v1"), ("resolve", "v1")]

    _write(workspace, "hmr_probe_provider", _PROVIDER.format(version="v2"))
    # Only the provider's own module is accepted: the shared `Key` lives in a module of its own
    # and stays loaded, which is what `externals` is for — a re-imported key module would mint a
    # second `Key` object of one name and the loader's index refuses that by design.
    async with asyncio.timeout(10):
        await reload_modules(
            booted.runtime.root,
            _plan({"hmr_probe_provider"}, (provider,)),
            (provider, consumer),
            booted.loader,
        )
    await _settle(booted.runtime)

    assert ("release", "v1") in events
    assert ("acquire", "v2") in events
    assert events.count(("resolve", "v2")) == 1
    # the dependent re-resolved *after* the replacement installed its binding
    assert events.index(("acquire", "v2")) < events.index(("resolve", "v2"))
    assert events[-1] == ("resolve", "v2")

    await booted.runtime.shutdown()


async def test_transaction_rolls_back(workspace: Path) -> None:
    """On any failure every accepted module is `is`-identical to its pre-call object, and every
    stale entry is rebuilt — the ones that already swapped included (paper line 3578)."""
    _write(workspace, "hmr_probe_a", _PROBE.format(version="a1"))
    _write(workspace, "hmr_probe_b", _PROBE.format(version="b1"))
    a_events: list[tuple[str, str]] = []
    b_events: list[tuple[str, str]] = []
    entry_a = Entry(id="a", url="hmr_probe_a", config=a_events)
    entry_b = Entry(id="b", url="hmr_probe_b", config=b_events)

    tree = Tree(entries=(entry_a, entry_b), children=frozendict())
    booted = await boot(tree, resolver=ModuleResolver())
    await _settle(booted.runtime)

    a_module = sys.modules["hmr_probe_a"]
    b_module = sys.modules["hmr_probe_b"]
    a_before = booted.loader.fiber_of("a")
    b_before = booted.loader.fiber_of("b")
    assert a_before is not None and b_before is not None
    assert a_events == [("acquire", "a1")] and b_events == [("acquire", "b1")]

    # `a` edits cleanly and `b` does not parse, so the batch swaps `a` and then fails on `b`.
    _write(workspace, "hmr_probe_a", _PROBE.format(version="a2"))
    _write(workspace, "hmr_probe_b", _BROKEN)
    plan = _plan({"hmr_probe_a", "hmr_probe_b"}, (entry_a, entry_b))
    assert plan.swap == (entry_a, entry_b)

    with pytest.raises(SyntaxError):
        async with asyncio.timeout(10):
            await reload_modules(booted.runtime.root, plan, (entry_a, entry_b), booted.loader)
    await _settle(booted.runtime)

    # the caches: every accepted module is the object it was before the call
    assert sys.modules["hmr_probe_a"] is a_module
    assert sys.modules["hmr_probe_b"] is b_module

    # the entries: both live again, neither left in the half-reloaded state Algorithm 10 exists
    # to prevent, and both running the component the restored caches hold — `a`'s successful
    # swap undone with the rest
    a_after = booted.loader.fiber_of("a")
    b_after = booted.loader.fiber_of("b")
    assert a_after is not None and b_after is not None
    assert a_after.state is FiberState.ACTIVE
    assert b_after.state is FiberState.ACTIVE
    assert a_events == [
        ("acquire", "a1"),
        ("release", "a1"),
        ("acquire", "a2"),
        ("release", "a2"),
        ("acquire", "a1"),
    ]
    assert b_events == [("acquire", "b1"), ("release", "b1"), ("acquire", "b1")]

    await booted.runtime.shutdown()


async def test_a_clean_batch_leaves_no_rollback_behind(workspace: Path) -> None:
    """Two entries both swap, and neither is rebuilt from the backup."""
    _write(workspace, "hmr_probe_c", _PROBE.format(version="c1"))
    _write(workspace, "hmr_probe_d", _PROBE.format(version="d1"))
    c_events: list[tuple[str, str]] = []
    d_events: list[tuple[str, str]] = []
    entry_c = Entry(id="c", url="hmr_probe_c", config=c_events)
    entry_d = Entry(id="d", url="hmr_probe_d", config=d_events)

    tree = Tree(entries=(entry_c, entry_d), children=frozendict())
    booted = await boot(tree, resolver=ModuleResolver())
    await _settle(booted.runtime)

    _write(workspace, "hmr_probe_c", _PROBE.format(version="c2"))
    _write(workspace, "hmr_probe_d", _PROBE.format(version="d2"))
    async with asyncio.timeout(10):
        await reload_modules(
            booted.runtime.root,
            _plan({"hmr_probe_c", "hmr_probe_d"}, (entry_c, entry_d)),
            (entry_c, entry_d),
            booted.loader,
        )
    await _settle(booted.runtime)

    assert c_events == [("acquire", "c1"), ("release", "c1"), ("acquire", "c2")]
    assert d_events == [("acquire", "d1"), ("release", "d1"), ("acquire", "d2")]

    await booted.runtime.shutdown()


async def test_a_disabled_entry_in_the_batch_is_skipped_both_ways(workspace: Path) -> None:
    """A `disabled` entry declares no fiber, so it has no swap to make and nothing to roll back.

    It can reach `plan.swap`: `detect_stale` filters whatever entry list its caller hands it,
    and `disabled` is a field of `Entry` rather than something the staleness walk reads. The
    skip is this module's own ruling, not the design's — `revise` on such an entry would end at
    a retraction that has nothing to retract and the rollback's `enable` would then refuse it at
    `_instantiate` ("entry ... is disabled, so there is no fiber to instantiate"), which is a
    raise out of the recovery arm and the one shape the transaction exists to rule out.
    """
    _write(workspace, "hmr_probe_live", _PROBE.format(version="live1"))
    _write(workspace, "hmr_probe_off", _PROBE.format(version="off1"))
    live_events: list[tuple[str, str]] = []
    off_events: list[tuple[str, str]] = []
    live = Entry(id="live", url="hmr_probe_live", config=live_events)
    off = Entry(id="off", url="hmr_probe_off", config=off_events, disabled=True)

    tree = Tree(entries=(live, off), children=frozendict())
    booted = await boot(tree, resolver=ModuleResolver())
    await _settle(booted.runtime)

    assert booted.loader.fiber_of("off") is None
    assert off_events == []

    _write(workspace, "hmr_probe_live", _PROBE.format(version="live2"))
    plan = _plan({"hmr_probe_live", "hmr_probe_off"}, (off, live))
    async with asyncio.timeout(10):
        await reload_modules(booted.runtime.root, plan, (live, off), booted.loader)
    await _settle(booted.runtime)

    assert live_events == [("acquire", "live1"), ("release", "live1"), ("acquire", "live2")]
    assert booted.loader.fiber_of("off") is None
    assert off_events == []

    await booted.runtime.shutdown()


async def test_an_entry_newly_marked_disabled_is_left_alone(workspace: Path) -> None:
    """A `disabled` entry the loader *does* hold is skipped too: HMR applies no `disabled` change.

    `test_a_disabled_entry_in_the_batch_is_skipped_both_ways` covers the entry that was born
    disabled, which has no record either. This is the other half of the `disabled` test and the
    only one that discriminates it from the record test: a live entry whose new `Entry` object
    carries the flag. Clearing or setting `disabled` is `Loader.disable`/`.enable`'s change
    (line 3423) and reaches the loader through `apply`; a module reload must not apply it as a
    side effect, and a `revise` here would end at the retraction (`revise` returns at a disabled
    entry) and leave the rollback's `enable` refusing it at `_instantiate`.
    """
    _write(workspace, "hmr_probe_stay", _PROBE.format(version="stay1"))
    stay_events: list[tuple[str, str]] = []
    stay = Entry(id="stay", url="hmr_probe_stay", config=stay_events)

    booted = await boot(Tree(entries=(stay,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)
    before = booted.loader.fiber_of("stay")
    assert before is not None
    assert stay_events == [("acquire", "stay1")]

    _write(workspace, "hmr_probe_stay", _PROBE.format(version="stay2"))
    switched_off = Entry(id="stay", url="hmr_probe_stay", config=stay_events, disabled=True)
    async with asyncio.timeout(10):
        await reload_modules(
            booted.runtime.root,
            _plan({"hmr_probe_stay"}, (switched_off,)),
            (switched_off,),
            booted.loader,
        )
    await _settle(booted.runtime)

    assert booted.loader.fiber_of("stay") is before
    assert before.state is FiberState.ACTIVE
    assert stay_events == [("acquire", "stay1")]

    await booted.runtime.shutdown()


async def test_an_entry_the_loader_does_not_hold_is_skipped_both_ways(workspace: Path) -> None:
    """An entry no record realizes is neither swapped nor **created** by the rollback.

    `detect_stale` filters whatever entry list its caller hands it against the import graph
    alone — nothing in Algorithms 8-10 reads the loader's record table — so an entry the loader
    never brought up can reach `plan.swap`. `revise` refuses it by name and `enable`'s
    no-record arm *instantiates* it, so a batch containing one used to fail outright and then
    bring up a fiber the call had never taken down, undoing the clean swaps alongside it. That
    is the opposite of all-or-nothing, so such an entry is skipped in both loops.
    """
    _write(workspace, "hmr_probe_held", _PROBE.format(version="held1"))
    _write(workspace, "hmr_probe_ghost", _PROBE.format(version="ghost1"))
    held_events: list[tuple[str, str]] = []
    ghost_events: list[tuple[str, str]] = []
    held = Entry(id="held", url="hmr_probe_held", config=held_events)
    ghost = Entry(id="ghost", url="hmr_probe_ghost", config=ghost_events)

    booted = await boot(Tree(entries=(held,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)
    # The ghost's module is imported, so the plan really does evict it; the loader holds no
    # entry for it.
    importlib.import_module("hmr_probe_ghost")
    assert booted.loader.fiber_of("ghost") is None

    _write(workspace, "hmr_probe_held", _PROBE.format(version="held2"))
    plan = _plan({"hmr_probe_held", "hmr_probe_ghost"}, (held, ghost))
    assert plan.swap == (held, ghost)
    async with asyncio.timeout(10):
        await reload_modules(booted.runtime.root, plan, (held, ghost), booted.loader)
    await _settle(booted.runtime)

    assert held_events == [("acquire", "held1"), ("release", "held1"), ("acquire", "held2")]
    assert booted.loader.fiber_of("ghost") is None
    assert ghost_events == []

    await booted.runtime.shutdown()


async def test_rollback_reinstalls_the_provision_of_the_entry_that_failed(
    workspace: Path,
) -> None:
    """The recovery arm's O-Insert is at the same `(key, realm)` the pre-call fiber claimed.

    §1.14 bolds the reason: without `Runtime.remove`, children before parent, Lemma 62(2)
    leaves the retired row's provision claim standing and the reinsertion raises
    `ProvisionConflict`. `test_no_accept_boundaries_needed` covers that on the forward swap;
    this is the same O-Insert on the **rollback**, for the entry whose own re-import failed —
    the one the forward `revise` retracted and could not replace. Its dependent, which
    declares nothing about HMR, resolves the restored binding afterwards.
    """
    _write(workspace, "hmr_probe_keys", _KEYS)
    _write(workspace, "hmr_probe_rprovider", _PROVIDER.format(version="v1"))
    _write(workspace, "hmr_probe_rconsumer", _CONSUMER)
    events: list[tuple[str, str]] = []
    provider = Entry(id="provider", url="hmr_probe_rprovider", config=events)
    consumer = Entry(id="consumer", url="hmr_probe_rconsumer", config=events)

    tree = Tree(entries=(provider, consumer), children=frozendict())
    booted = await boot(tree, resolver=ModuleResolver())
    await _settle(booted.runtime)
    assert events == [("acquire", "v1"), ("resolve", "v1")]
    provider_module = sys.modules["hmr_probe_rprovider"]

    _write(workspace, "hmr_probe_rprovider", _BROKEN)
    plan = _plan({"hmr_probe_rprovider"}, (provider,))

    with pytest.raises(SyntaxError):
        async with asyncio.timeout(10):
            await reload_modules(booted.runtime.root, plan, (provider, consumer), booted.loader)
    await _settle(booted.runtime)

    assert sys.modules["hmr_probe_rprovider"] is provider_module
    rebuilt = booted.loader.fiber_of("provider")
    assert rebuilt is not None
    assert rebuilt.state is FiberState.ACTIVE
    # No `ProvisionConflict` reached the rebuilt fiber: the pre-call row was removed first.
    assert rebuilt.outcome is None
    # The whole ledger: the pre-call binding withdrawn, then installed again by the rebuild,
    # then re-resolved by the dependent that was never told HMR exists.
    assert events == [
        ("acquire", "v1"),
        ("resolve", "v1"),
        ("release", "v1"),
        ("acquire", "v1"),
        ("resolve", "v1"),
    ]

    await booted.runtime.shutdown()


async def test_rollback_reinstalls_the_provision_of_an_entry_that_swapped(
    workspace: Path,
) -> None:
    """The same O-Insert for an entry that **swapped cleanly** before a later one failed.

    This is paper line 3578's own case — "undoing the swaps already made" — with a component
    that provides a key, and it was the shape the transaction's guarantee was unsound in until
    the wave-7 integration. The forward `revise` arms the v2 replacement's `ctx.use` and returns
    before the armed callback has inserted the row; the rollback then retires that fiber and
    `_retract` finds no row to O-Remove, so `Runtime.remove` is skipped. The callback ran later
    all the same and registered a **retired** row, whose provision claim is exactly Lemma
    62(2)'s vestigial entry, so the rollback's reinsertion of v1 raised `ProvisionConflict` and
    the entry the batch was supposed to leave untouched ended with no live provider at all.
    `Context.use`'s callback now tests `fiber.retired` before O-Insert's premise and takes no
    O-Insert for a fiber already out of service, which is what this asserts the endpoint of.

    The second entry is the provider's own *dependent*, which is what makes the window wide
    enough to reach: its retirement is a chained unload/reload the provider's first retirement
    already started, so `revise`'s own awaits are spent on that chain rather than on the window
    the armed callback needs. The assertions below do not depend on the window being hit — they
    are the rollback's own guarantee either way — so a scheduling change cannot silently cost
    this test its subject; `..._context.py::test_a_fiber_retired_before_its_own_o_insert_is_never_inserted`
    is what pins the mechanism directly.
    """
    _write(workspace, "hmr_probe_keys", _KEYS)
    _write(workspace, "hmr_probe_sprovider", _PROVIDER.format(version="v1"))
    _write(workspace, "hmr_probe_sconsumer", _CONSUMER)
    events: list[tuple[str, str]] = []
    provider = Entry(id="provider", url="hmr_probe_sprovider", config=events)
    consumer = Entry(id="consumer", url="hmr_probe_sconsumer", config=events)

    tree = Tree(entries=(provider, consumer), children=frozendict())
    booted = await boot(tree, resolver=ModuleResolver())
    await _settle(booted.runtime)
    assert events == [("acquire", "v1"), ("resolve", "v1")]
    provider_module = sys.modules["hmr_probe_sprovider"]

    # The provider edits cleanly and the consumer does not parse, so the provider swaps to v2
    # and the batch then fails on the consumer.
    _write(workspace, "hmr_probe_sprovider", _PROVIDER.format(version="v2"))
    _write(workspace, "hmr_probe_sconsumer", _BROKEN)
    plan = _plan({"hmr_probe_sprovider", "hmr_probe_sconsumer"}, (provider, consumer))
    assert plan.swap == (provider, consumer)

    with pytest.raises(SyntaxError):
        async with asyncio.timeout(10):
            await reload_modules(booted.runtime.root, plan, (provider, consumer), booted.loader)
    await _settle(booted.runtime)

    assert sys.modules["hmr_probe_sprovider"] is provider_module
    rebuilt = booted.loader.fiber_of("provider")
    assert rebuilt is not None
    assert rebuilt.state is FiberState.ACTIVE
    assert rebuilt.outcome is None
    assert events[-1] == ("resolve", "v1")

    await booted.runtime.shutdown()


async def test_a_failing_rollback_still_rebuilds_the_rest_and_reports_the_reload(
    workspace: Path,
) -> None:
    """The rollback is total over the batch, and the error that propagates is the original.

    An `enable` that raises used to abandon every entry behind it and surface *itself* in place
    of the import failure — the half-reloaded state Line 12's `throw error` is supposed to be
    reporting, under an error that names the wrong file. §2.9's shape for the same problem one
    level down is `lifo`'s: continue past the raise, group the failures, chain them onto what
    propagates.
    """
    _write(workspace, "hmr_probe_p", _PROBE.format(version="p1"))
    _write(workspace, "hmr_probe_q", _PROBE.format(version="q1"))
    p_events: list[tuple[str, str]] = []
    q_events: list[tuple[str, str]] = []
    entry_p = Entry(id="p", url="hmr_probe_p", config=p_events)
    entry_q = Entry(id="q", url="hmr_probe_q", config=q_events)

    resolver = CountingResolver()
    tree = Tree(entries=(entry_p, entry_q), children=frozendict())
    booted = await boot(tree, resolver=resolver)
    await _settle(booted.runtime)

    _write(workspace, "hmr_probe_p", _PROBE.format(version="p2"))
    _write(workspace, "hmr_probe_q", _BROKEN)
    plan = _plan({"hmr_probe_p", "hmr_probe_q"}, (entry_p, entry_q))
    # One further load of `p` — the forward swap's — and the rollback's is declined.
    resolver.allowance = {"hmr_probe_p": 1}

    with pytest.raises(SyntaxError) as caught:
        async with asyncio.timeout(10):
            await reload_modules(booted.runtime.root, plan, (entry_p, entry_q), booted.loader)
    await _settle(booted.runtime)

    # The reload's own failure is what propagates; the rollback's is chained to it.
    cause = caught.value.__cause__
    assert isinstance(cause, RecoveryFailed)
    assert [type(exc) for exc in cause.exceptions] == [RuntimeError]

    # `q` sits behind `p` in the batch and is rebuilt all the same.
    assert q_events == [("acquire", "q1"), ("release", "q1"), ("acquire", "q1")]
    q_after = booted.loader.fiber_of("q")
    assert q_after is not None
    assert q_after.state is FiberState.ACTIVE
    # `p` could not be rebuilt and is honestly absent rather than silently half-live.
    assert p_events == [("acquire", "p1"), ("release", "p1"), ("acquire", "p2"), ("release", "p2")]
    assert booted.loader.fiber_of("p") is None

    await booted.runtime.shutdown()


def test_the_finder_is_refreshed_only_when_a_file_appeared(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`importlib.invalidate_caches()` runs on `plan.refresh_finder` and not otherwise (§1.12).

    A finder refresh has no observable of its own — it drops directory listings whose staleness
    the test would have to race to create — so it is counted through a spy that **calls the real
    function**. What is asserted is the behaviour the design row states: the plan's flag is what
    decides, and `refresh_finder` is `accepted - loaded`, the "a file appeared" case.
    """
    _write(workspace, "hmr_probe_finder", 'VALUE = "f"\n')
    importlib.import_module("hmr_probe_finder")

    refreshes: list[None] = []
    real = importlib.invalidate_caches

    def spy() -> None:
        refreshes.append(None)
        real()

    monkeypatch.setattr(importlib, "invalidate_caches", spy)

    settled = _plan({"hmr_probe_finder"}, ())
    assert settled.refresh_finder is False
    restore_caches(invalidate_caches(settled))
    assert refreshes == []

    appeared = _plan({"hmr_probe_finder", "hmr_probe_finder_brand_new"}, ())
    assert appeared.refresh_finder is True
    restore_caches(invalidate_caches(appeared))
    assert refreshes == [None]


# -- the engine as a component ---------------------------------------------------------------


async def test_hmr_is_an_ordinary_component() -> None:
    """`@cordisjs/hmr` has no privileged hook: it injects nothing, provides nothing, and the
    fiber it instantiates installs nothing in the store (paper line 3490)."""
    assert hmr.inject == frozendict()
    assert hmr.provide == frozenset()
    assert hmr.update is None

    runtime = Runtime()
    before = runtime.store
    fiber = runtime.root.use(hmr, HmrConfig())
    async with asyncio.timeout(10):
        await runtime.settle()
        await runtime.idle()

    assert fiber.state is FiberState.ACTIVE
    assert runtime.store == before

    await runtime.shutdown()


def test_hmr_config_defaults() -> None:
    """`HmrConfig`'s three fields and their defaults (§1.14)."""
    config = HmrConfig()
    assert config.roots == ()
    assert config.externals == frozenset()
    assert config.debounce_ms == 100


# -- a key defined by a module that is reloaded ----------------------------------------------

_OWN_KEY = '''
    """A provider that declares its own `Key`, so every re-import makes a new one."""

    from cordis import Component, Key

    OWN = Key("probe:own")
    VERSION = {version!r}


    def apply(ctx, config):
        ctx.set(OWN, VERSION)


    component = Component(apply=apply, inject=frozendict(), provide=frozenset({{OWN}}), name="own")
'''

_OWN_KEY_CONSUMER = """
    from cordis import Component
    from hmr_probe_own import OWN

    IMPORTS = frozenset({"hmr_probe_own"})


    def apply(ctx, config):
        config.append(("resolve", ctx[OWN]))


    component = Component(apply=apply, inject=frozendict({OWN: None}), provide=frozenset(), name="user")
"""

_HELPED = """
    from cordis import Component
    from hmr_probe_keys import PROBE
    import hmr_probe_helper

    IMPORTS = frozenset({"hmr_probe_keys", "hmr_probe_helper"})


    def apply(ctx, config):
        ctx.set(PROBE, hmr_probe_helper.VERSION)
        config.append(("acquire", hmr_probe_helper.VERSION))


    component = Component(apply=apply, inject=frozendict(), provide=frozenset({PROBE}), name="helped")
"""


@pytest.mark.parametrize("consumer_first", [False, True])
async def test_a_module_that_declares_its_own_key_reloads(workspace: Path, consumer_first: bool) -> None:
    """The key the old module made is let go with the fibers that declared it (lines 3483-3489).

    The provider and the dependent that imports its key are both stale, and whichever is swapped
    first, the other still declares the old `Key` object until its own turn.
    """
    _write(workspace, "hmr_probe_own", _OWN_KEY.format(version="v1"))
    _write(workspace, "hmr_probe_user", _OWN_KEY_CONSUMER)
    events: list[tuple[str, str]] = []
    provider = Entry(id="own", url="hmr_probe_own", config=events)
    user = Entry(id="user", url="hmr_probe_user", config=events)
    entries = (user, provider) if consumer_first else (provider, user)

    booted = await boot(Tree(entries=entries, children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)

    for version in ("v2", "v3"):
        _write(workspace, "hmr_probe_own", _OWN_KEY.format(version=version))
        await _edit(booted.loader, booted.runtime, {"hmr_probe_own"}, entries)

    assert events == [("resolve", "v1"), ("resolve", "v2"), ("resolve", "v3")]
    assert booted.loader.keys["probe:own"] is sys.modules["hmr_probe_own"].OWN

    await booted.runtime.shutdown()


async def test_editing_only_a_helper_reloads_past_an_unchanged_keys_module(workspace: Path) -> None:
    """Algorithm 9 folds the stale tree into `accepted`, so the unchanged keys module is evicted
    with the helper and its `Key` is a new object."""
    _write(workspace, "hmr_probe_keys", _KEYS)
    _write(workspace, "hmr_probe_helper", 'VERSION = "v1"\n')
    _write(workspace, "hmr_probe_helped", _HELPED)
    events: list[tuple[str, str]] = []
    entry = Entry(id="helped", url="hmr_probe_helped", config=events)

    booted = await boot(Tree(entries=(entry,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)

    _write(workspace, "hmr_probe_helper", 'VERSION = "v2"\n')
    await _edit(booted.loader, booted.runtime, {"hmr_probe_helper"}, (entry,))

    assert events == [("acquire", "v1"), ("acquire", "v2")]

    await booted.runtime.shutdown()


async def test_a_rolled_back_key_module_can_be_reloaded_once_fixed(workspace: Path) -> None:
    """The rollback puts the old module's key back, and the failed version leaves nothing that
    refuses the corrected one."""
    _write(workspace, "hmr_probe_own", _OWN_KEY.format(version="v1"))
    _write(workspace, "hmr_probe_user", _OWN_KEY_CONSUMER)
    _write(workspace, "hmr_probe_b", _PROBE.format(version="b1"))
    events: list[tuple[str, str]] = []
    other: list[tuple[str, str]] = []
    entries = (
        Entry(id="own", url="hmr_probe_own", config=events),
        Entry(id="user", url="hmr_probe_user", config=events),
        Entry(id="b", url="hmr_probe_b", config=other),
    )
    booted = await boot(Tree(entries=entries, children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)
    old_key = sys.modules["hmr_probe_own"].OWN

    _write(workspace, "hmr_probe_own", _OWN_KEY.format(version="v2"))
    _write(workspace, "hmr_probe_b", _BROKEN)
    with pytest.raises(SyntaxError):
        await _edit(booted.loader, booted.runtime, {"hmr_probe_own", "hmr_probe_b"}, entries)
    await _settle(booted.runtime)

    assert booted.loader.keys["probe:own"] is old_key
    assert events[-1] == ("resolve", "v1")

    _write(workspace, "hmr_probe_b", _PROBE.format(version="b2"))
    await _edit(booted.loader, booted.runtime, {"hmr_probe_own", "hmr_probe_b"}, entries)

    assert events[-1] == ("resolve", "v2")
    assert other[-1] == ("acquire", "b2")

    await booted.runtime.shutdown()


async def test_a_reload_that_would_split_a_live_key_is_refused(workspace: Path) -> None:
    """A dependent left out of the batch still declares the old `Key`, so the new one is refused:
    the two would resolve to two store slots under one name."""
    _write(workspace, "hmr_probe_own", _OWN_KEY.format(version="v1"))
    _write(workspace, "hmr_probe_user", _OWN_KEY_CONSUMER)
    events: list[tuple[str, str]] = []
    provider = Entry(id="own", url="hmr_probe_own", config=events)
    user = Entry(id="user", url="hmr_probe_user", config=events)
    booted = await boot(Tree(entries=(provider, user), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)
    old_key = sys.modules["hmr_probe_own"].OWN

    _write(workspace, "hmr_probe_own", _OWN_KEY.format(version="v2"))
    with pytest.raises(CordisError, match="two distinct Key objects"):
        await _edit(booted.loader, booted.runtime, {"hmr_probe_own"}, (provider,))
    await _settle(booted.runtime)

    assert booted.loader.keys["probe:own"] is old_key
    assert events == [("resolve", "v1"), ("resolve", "v1")]

    await booted.runtime.shutdown()


async def test_a_key_no_live_entry_declares_may_be_replaced(workspace: Path) -> None:
    """Removing an entry and adding it again after its module was re-imported is not a clash."""
    _write(workspace, "hmr_probe_own", _OWN_KEY.format(version="v1"))
    entry = Entry(id="own", url="hmr_probe_own")
    booted = await boot(Tree(entries=(entry,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)

    await booted.loader.apply(Tree(entries=(), children=frozendict()))
    del sys.modules["hmr_probe_own"]
    await booted.loader.apply(Tree(entries=(entry,), children=frozendict()))
    await _settle(booted.runtime)

    fiber = booted.loader.fiber_of("own")
    assert fiber is not None
    assert fiber.state is FiberState.ACTIVE

    await booted.runtime.shutdown()


# -- a group's child -------------------------------------------------------------------------


def _nested(events: list[tuple[str, str]]) -> tuple[Entry, Entry]:
    child = Entry(id="c", url="hmr_probe_child", config=events)
    return Entry(id="g", url="cordis:group", config=(child,)), child


async def test_a_rolled_back_group_child_stays_its_groups(workspace: Path) -> None:
    """Algorithm 10 rebuilds the child where it stood, so the group still retires it and can
    still load it (lines 3576-3579)."""
    _write(workspace, "hmr_probe_child", _PROBE.format(version="v1"))
    events: list[tuple[str, str]] = []
    parent, child = _nested(events)
    booted = await boot(Tree(entries=(parent,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)

    _write(workspace, "hmr_probe_child", _BROKEN)
    with pytest.raises(SyntaxError):
        await _edit(booted.loader, booted.runtime, {"hmr_probe_child"}, (parent, child))
    await _settle(booted.runtime)
    assert events[-1] == ("acquire", "v1")

    _write(workspace, "hmr_probe_child", _PROBE.format(version="v2"))
    del sys.modules["hmr_probe_child"]
    await booted.loader.revise(parent)
    await _settle(booted.runtime)

    again = booted.loader.fiber_of("g")
    assert again is not None
    assert again.outcome is None
    assert events[-2:] == [("release", "v1"), ("acquire", "v2")]

    await booted.loader.disable(replace(parent, disabled=True))
    await _settle(booted.runtime)

    assert events[-1] == ("release", "v2")

    await booted.runtime.shutdown()


async def test_a_disabled_groups_child_is_not_brought_up_by_a_reload(workspace: Path) -> None:
    """A retired fiber has nothing to swap, and the reload must not mount one elsewhere."""
    _write(workspace, "hmr_probe_child", _PROBE.format(version="v1"))
    events: list[tuple[str, str]] = []
    parent, child = _nested(events)
    booted = await boot(Tree(entries=(parent,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)
    await booted.loader.disable(replace(parent, disabled=True))
    await _settle(booted.runtime)

    _write(workspace, "hmr_probe_child", _PROBE.format(version="v2"))
    await _edit(booted.loader, booted.runtime, {"hmr_probe_child"}, (parent, child))

    assert events == [("acquire", "v1"), ("release", "v1")]

    await booted.loader.enable(parent)
    await _settle(booted.runtime)

    assert events[-1] == ("acquire", "v2")

    await booted.runtime.shutdown()


# -- a package that re-exports a name over its submodule's -----------------------------------

_SHADOWED = '''
    """`pack.thing` is the function, not the submodule it came from."""

    from hmr_probe_shadow.thing import thing
'''

_THING = """
    def thing():
        return {version!r}
"""

_CALLER = """
    from cordis import Component
    import hmr_probe_shadow

    IMPORTS = frozenset({"hmr_probe_shadow.thing"})


    def apply(ctx, config):
        config.append(("call", hmr_probe_shadow.thing()))


    component = Component(apply=apply, inject=frozendict(), provide=frozenset(), name="caller")
"""


def _shadow_package(workspace: Path) -> None:
    (workspace / "hmr_probe_shadow").mkdir()
    _write(workspace, "hmr_probe_shadow/__init__", _SHADOWED)
    _write(workspace, "hmr_probe_shadow/thing", _THING.format(version="v1"))


@pytest.mark.parametrize("edit", [_THING.format(version="v2"), _BROKEN, None])
async def test_a_reload_leaves_a_re_exported_name_as_the_package_bound_it(
    workspace: Path, edit: str | None
) -> None:
    """The package is not reloaded, so it keeps what it bound, whether the batch is applied,
    rolled back, or the submodule's file is gone (Algorithm 10 Lines 2 and 8)."""
    _shadow_package(workspace)
    _write(workspace, "hmr_probe_caller", _CALLER)
    events: list[tuple[str, str]] = []
    entry = Entry(id="caller", url="hmr_probe_caller", config=events)
    booted = await boot(Tree(entries=(entry,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)
    package = sys.modules["hmr_probe_shadow"]
    bound = package.thing

    path = workspace / "hmr_probe_shadow" / "thing.py"
    if edit is None:
        path.unlink()
    else:
        _write(workspace, "hmr_probe_shadow/thing", edit)
    if edit == _BROKEN:
        with pytest.raises(SyntaxError):
            await _edit(booted.loader, booted.runtime, {"hmr_probe_shadow.thing"}, (entry,))
    else:
        await _edit(booted.loader, booted.runtime, {"hmr_probe_shadow.thing"}, (entry,))
    await _settle(booted.runtime)

    assert package.thing is bound
    fiber = booted.loader.fiber_of("caller")
    assert fiber is not None
    assert fiber.outcome is None
    assert events[-1] == ("call", "v1")

    await booted.runtime.shutdown()


def test_restoring_the_caches_restores_a_re_exported_name(workspace: Path) -> None:
    """Footnote 3's record is what the parent bound, which need not be the submodule."""
    _shadow_package(workspace)
    importlib.invalidate_caches()
    package = importlib.import_module("hmr_probe_shadow")
    submodule = sys.modules["hmr_probe_shadow.thing"]
    bound = package.thing

    restore_caches(invalidate_caches(_plan({"hmr_probe_shadow.thing"}, ())))

    assert package.thing is bound
    assert sys.modules["hmr_probe_shadow.thing"] is submodule


# -- a module Algorithm 8 declined, under a package the batch reloads ------------------------

_APP = """
    from cordis import Component
    from hmr_probe_app import logic

    IMPORTS = frozenset({"hmr_probe_app.logic"})


    def apply(ctx, config):
        config.append(("run", logic.VERSION, logic.state))


    component = Component(apply=apply, inject=frozendict(), provide=frozenset(), name="app")
"""

_LOGIC = """
    from hmr_probe_app import native, state

    IMPORTS = frozenset({{"hmr_probe_app.native", "hmr_probe_app.state"}})
    VERSION = {version!r}
"""


@pytest.mark.parametrize("edit", [_LOGIC.format(version="v2"), _BROKEN], ids=["applied", "rolled back"])
async def test_a_reload_leaves_declined_and_external_submodules_loaded(workspace: Path, edit: str) -> None:
    """The submodules Algorithm 8 declined keep their module objects, bound on the package as
    before, whether the batch is applied or rolled back."""
    (workspace / "hmr_probe_app").mkdir()
    _write(workspace, "hmr_probe_app/__init__", _APP)
    _write(workspace, "hmr_probe_app/logic", _LOGIC.format(version="v1"))
    _write(workspace, "hmr_probe_app/state", "IMPORTS = frozenset()\n")
    _write(workspace, "hmr_probe_app/native", "IMPORTS = frozenset()\n")
    events: list[tuple[str, str, object]] = []
    entry = Entry(id="app", url="hmr_probe_app", config=events)
    booted = await boot(Tree(entries=(entry,), children=frozendict()), resolver=ModuleResolver())
    await _settle(booted.runtime)
    state = sys.modules["hmr_probe_app.state"]
    native = sys.modules["hmr_probe_app.native"]

    _write(workspace, "hmr_probe_app/logic", edit)
    imports = ModuleResolver().imports
    classified = classify_modules(
        frozenset({"hmr_probe_app.logic"}), frozenset({"hmr_probe_app.native"}), imports
    )
    accepted, stale = detect_stale((entry,), classified.accepted, classified.declined, imports)
    plan = plan_module_reload(accepted, stale, frozenset(sys.modules), declined=classified.declined)

    async def reload() -> None:
        async with asyncio.timeout(10):
            await reload_modules(booted.runtime.root, plan, (entry,), booted.loader)

    if edit == _BROKEN:
        with pytest.raises(SyntaxError):
            await reload()
    else:
        await reload()
    await _settle(booted.runtime)

    package = sys.modules["hmr_probe_app"]
    assert sys.modules["hmr_probe_app.state"] is state and package.state is state
    assert sys.modules["hmr_probe_app.native"] is native and package.native is native
    assert events[-1] == ("run", "v1" if edit == _BROKEN else "v2", state)

    await booted.runtime.shutdown()
