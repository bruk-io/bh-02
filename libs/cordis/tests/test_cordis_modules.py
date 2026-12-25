"""Algorithms 8 and 9: Line 19 reproduced as written (OD-9), the cycle default, `dependencies`
stopping at `declined`, and `detect_stale` iterated to a fixpoint - order-independent and
still cascading (OD-10). Plus `plan_module_reload`'s dotted-prefix expansion and parent naming,
and the three phases run in §2.7's order over one graph.

Line 9's frontier order is its own pair of tests: Algorithm 8 leaves the order unspecified and
the orders disagree about `declined`, so the port fixes it and these pin both halves of that -
the order it fixed, and that fixing it bought determinism rather than a better answer.

U6 (DESIGN.md §1.12, §5 row U6). `Imports` is driven by plain `dict`-backed closures here,
never `FakeResolver`: a dict of forward edges is the whole contract `classify_modules`,
`dependencies` and `detect_stale` need, and building one needs no `Component`.
"""

from collections.abc import Mapping
from itertools import permutations

from cordis.composition import Entry
from cordis.modules import (
    Classification,
    Imports,
    ReloadPlan,
    classify_modules,
    dependencies,
    detect_stale,
    plan_module_reload,
)


def _imports(graph: Mapping[str, frozenset[str]]) -> tuple[list[str], Imports]:
    """A counting `Imports` closure over a fixed forward-edge graph.

    Returns the closure and a `calls` list recording every url it was asked about, so a test
    can assert on the walk's visitation discipline directly rather than restate it.
    """
    calls: list[str] = []

    def imports(url: str) -> frozenset[str]:
        calls.append(url)
        return graph.get(url, frozenset())

    return calls, imports


# --- Algorithm 8: classify_modules --------------------------------------------------------


def test_classification_invariants() -> None:
    """`accepted ∩ declined = ∅`; `stashed ⊆ accepted`; `externals ⊆ declined`.

    Holds as a consequence of Algorithm 8's own seeding (Line 2/3) and its two decision
    branches (Lines 10-17 only ever add a *pending* url to exactly one side), given disjoint
    `stashed`/`externals` inputs — the algorithm takes no intersection of its own, so
    disjointness is a precondition on the caller, not a checked postcondition.
    """
    graph = {
        "a": frozenset({"b"}),
        "b": frozenset({"helper"}),
        "helper": frozenset(),
        "ext": frozenset({"helper"}),
    }
    _, imports = _imports(graph)
    stashed = frozenset({"a"})
    externals = frozenset({"ext"})

    result = classify_modules(stashed, externals, imports)

    assert isinstance(result, Classification)
    assert result.accepted & result.declined == frozenset()
    assert stashed <= result.accepted
    assert externals <= result.declined


def test_accepted_growth() -> None:
    """Acyclic: `accepted == stashed` exactly. A cycle back into stashed grows it.

    The acyclic case: nothing downstream of a stashed file imports a stashed file (that would
    itself be a cycle), so Line 10's test never fires and `pending` is entirely declined.
    The cyclic case: a direct cycle into the stashed module (`b` imports the stashed `a`) is
    decided the first time `b` is tested, because `a` is already accepted from the seed —
    `accepted` grows strictly past `stashed`.
    """
    acyclic_graph = {
        "a": frozenset({"b"}),
        "b": frozenset({"c"}),
        "c": frozenset(),
    }
    _, acyclic_imports = _imports(acyclic_graph)
    acyclic = classify_modules(frozenset({"a"}), frozenset(), acyclic_imports)
    assert acyclic.accepted == frozenset({"a"})
    assert acyclic.declined == frozenset({"b", "c"})

    cyclic_graph = {
        "a": frozenset({"b"}),
        "b": frozenset({"a"}),
    }
    _, cyclic_imports = _imports(cyclic_graph)
    cyclic = classify_modules(frozenset({"a"}), frozenset(), cyclic_imports)
    assert cyclic.accepted == frozenset({"a", "b"})
    assert "b" not in cyclic.declined


def test_classify_modules_cycle_with_no_progress_defaults_to_declined() -> None:
    """OD-9, pinned: a frontier cycle that offers Line 19 nothing to decide in a pass
    defaults to `declined` without ever being tested against the fixed point.

    `a` (stashed) imports `b`; `b` imports `c`; `c` imports back to `a`. `b` is the only
    frontier member in the first pass; its import `c` is neither accepted nor fully declined,
    so Line 19 grows `pending` by `{c}` **without** setting `progress`. The pass ends with no
    progress and the loop exits immediately — `declined` absorbs the whole frontier on Line 21
    having tested `c` against nothing. This is the paper's own algorithm, reproduced as
    written (DESIGN.md OD-9): not a bug in this port.
    """
    graph = {
        "a": frozenset({"b"}),
        "b": frozenset({"c"}),
        "c": frozenset({"a"}),
    }
    _, imports = _imports(graph)

    result = classify_modules(frozenset({"a"}), frozenset(), imports)

    assert result.accepted == frozenset({"a"})
    assert result.declined == frozenset({"b", "c"})


def test_classify_modules_frontier_order_is_fixed() -> None:
    """Line 9's iteration order is ascending name order, and `declined` depends on it.

    `root` (stashed) imports a chain `a1 → root`, `a2 → a1`, `a3 → a2` and `w → {a3, ghost}`,
    so the first pass's frontier is `{a1, a2, a3, w}` and *only* the ascending order decides
    all four in one pass: each `ai` is accepted off the one before it, and `w` is then accepted
    off `a3` before Line 19 ever runs for it. Under any other order `w` is tested while `a3` is
    still undecided, Line 19 grows `pending` by `ghost`, and `ghost` — a leaf, so Line 14 holds
    vacuously — ends up `declined`. 23 of the 24 orders of that frontier therefore answer
    `declined = {ghost}` and one answers `declined = ∅`, which is why the port fixes the order
    instead of iterating a `set` whose order is seeded per process.
    """
    graph = {
        "root": frozenset({"a1", "a2", "a3", "w"}),
        "a1": frozenset({"root"}),
        "a2": frozenset({"a1"}),
        "a3": frozenset({"a2"}),
        "w": frozenset({"a3", "ghost"}),
        "ghost": frozenset(),
    }
    _, imports = _imports(graph)

    result = classify_modules(frozenset({"root"}), frozenset(), imports)

    assert result.accepted == frozenset({"root", "a1", "a2", "a3", "w"})
    assert result.declined == frozenset()
    # never reached by Line 19, so Phase 2 may walk through it
    assert "ghost" not in result.accepted | result.declined


def test_classify_modules_fixed_order_is_determinism_not_insight() -> None:
    """The same chain named so ascending order walks it *backwards*: `ghost` does leak.

    `a_leak → {b3, ghost}`, `b3 → c2`, `c2 → d1`, `d1 → root`. Ascending order tests `a_leak`
    first, while `b3` is undecided, so Line 19 pulls `ghost` into `pending` and Line 14 declines
    it vacuously on the next pass. Everything else still settles. Pinning this is the point:
    fixing Line 9's order buys reproducibility, **not** a smarter classification, and a later
    change that quietly made `classify_modules` prefer the "best" order would be a different
    algorithm from the paper's.
    """
    graph = {
        "root": frozenset({"a_leak", "b3", "c2", "d1"}),
        "d1": frozenset({"root"}),
        "c2": frozenset({"d1"}),
        "b3": frozenset({"c2"}),
        "a_leak": frozenset({"b3", "ghost"}),
        "ghost": frozenset(),
    }
    _, imports = _imports(graph)

    result = classify_modules(frozenset({"root"}), frozenset(), imports)

    assert result.accepted == frozenset({"root", "a_leak", "b3", "c2", "d1"})
    assert result.declined == frozenset({"ghost"})


def test_classify_modules_declines_a_frontier_leaf_vacuously() -> None:
    """Line 14 on a module with no imports: `∅ ⊆ declined` holds however empty `declined` is.

    `externals` is empty here, so nothing has been declined when `leaf` is tested — it is
    declined because the subset test is vacuous, which is the branch that makes an unchanged
    leaf a Phase 2 boundary rather than a module walked through.
    """
    graph = {"a": frozenset({"leaf"}), "leaf": frozenset()}
    _, imports = _imports(graph)

    result = classify_modules(frozenset({"a"}), frozenset(), imports)

    assert result.accepted == frozenset({"a"})
    assert result.declined == frozenset({"leaf"})


def test_classify_modules_with_nothing_stashed_decides_nothing() -> None:
    """No stashed file: the frontier is empty, the fixpoint exits on its first pass, and the
    externals pass straight through as `declined`."""
    _, imports = _imports({"ext": frozenset({"deep"})})

    result = classify_modules(frozenset(), frozenset({"ext"}), imports)

    assert result == Classification(accepted=frozenset(), declined=frozenset({"ext"}))


def test_classify_modules_url_in_both_inputs_lands_in_both() -> None:
    """The documented precondition, pinned: `stashed`/`externals` are read as disjoint.

    Algorithm 8 seeds `accepted ← stashed` and `declined ← externals` and takes no intersection,
    so a url in both comes out in both and §4.1's `accepted ∩ declined = ∅` row holds only for
    disjoint inputs. Deciding what a changed *external* file means — Phase 1 cannot reload it
    and the paper says it "triggers a full restart" — belongs to whatever drives the watcher,
    not to Algorithm 8, so this stays a precondition rather than a raise.
    """
    _, imports = _imports({"x": frozenset()})

    result = classify_modules(frozenset({"x"}), frozenset({"x"}), imports)

    assert result.accepted == frozenset({"x"})
    assert result.declined == frozenset({"x"})


def test_classify_modules_fixpoint_can_still_rescue_a_frontier_cycle() -> None:
    """A cycle that also has an exogenous decision in the same pass is not stuck by OD-9.

    `x` decides immediately because its own import, `ext`, is genuinely in `externals` (Line
    14's `⊆ declined` holds non-vacuously), which sets `progress` for that pass even though
    `b`'s cycle through `c` does not resolve yet. The next pass sees `c` reaching `a` in
    `accepted`, and the pass after that sees `b` reaching `c`. The fixpoint, run to
    completion, still grows `accepted` past `stashed` whenever *something* in the frontier
    decides each pass - the defect is narrowly about a pass that decides nothing at all.
    """
    graph = {
        "a": frozenset({"b", "x"}),
        "x": frozenset({"ext"}),
        "ext": frozenset(),
        "b": frozenset({"c"}),
        "c": frozenset({"a"}),
    }
    _, imports = _imports(graph)

    result = classify_modules(frozenset({"a"}), frozenset({"ext"}), imports)

    assert result.accepted == frozenset({"a", "b", "c"})
    assert result.declined == frozenset({"ext", "x"})


# --- Algorithm 9 Lines 1-8: dependencies --------------------------------------------------


def test_dependency_walk() -> None:
    """`declined` is a hard boundary; no module is visited twice.

    `root` reaches `mid` and, through it, `leaf`; `blocked` sits beyond `mid` but is declined,
    so the walk never crosses it, and `beyond` (only reachable through `blocked`) never
    appears in the tree or in the call log. A cycle back to `root` and a diamond through
    `mid` from two directions are both present, and the counting `imports` closure shows each
    url is asked about at most once despite that.
    """
    graph = {
        "root": frozenset({"mid", "leaf"}),
        "mid": frozenset({"leaf", "blocked", "root"}),
        "leaf": frozenset({"mid"}),
        "blocked": frozenset({"beyond"}),
        "beyond": frozenset(),
    }
    calls, imports = _imports(graph)

    tree = dependencies("root", frozenset({"blocked"}), imports)

    assert tree == frozenset({"root", "mid", "leaf"})
    assert "beyond" not in tree
    assert len(calls) == len(set(calls))  # no url visited twice


def test_dependency_walk_declined_root_is_empty() -> None:
    """Line 4's check applies to `root` itself: a declined root yields the empty tree."""
    graph = {"root": frozenset({"child"}), "child": frozenset()}
    _, imports = _imports(graph)

    tree = dependencies("root", frozenset({"root"}), imports)

    assert tree == frozenset()


def test_dependency_walk_root_outside_the_graph_is_its_own_tree() -> None:
    """Line 5 adds `root` before Line 6 asks for its children, so a module nothing is known
    about is still its own tree — which is what makes a stale entry's own url part of what
    Phase 3 evicts."""
    _, imports = _imports({})

    assert dependencies("lonely", frozenset(), imports) == frozenset({"lonely"})


# --- Algorithm 9 Lines 9-16, OD-10's fixpoint: detect_stale -------------------------------


def test_detect_is_order_independent() -> None:
    """Shuffling `entries` never changes which entries end up stale.

    Three entries: one imports the changed module directly, one only through an unchanged
    helper (so the helper is what the cascade folds into `accepted`, though `changed` is in
    that entry's transitive tree either way), and one reaches neither. Every permutation of the
    three must agree on the stale *set* (by entry id) and must return them as a subsequence
    of that permutation's own order. The genuinely order-sensitive case — an entry whose tree
    reaches `accepted` *only* through another entry's fold — is
    `test_detect_cascades_to_a_fixpoint`.
    """
    graph = {
        "direct": frozenset({"changed"}),
        "changed": frozenset(),
        "via_helper": frozenset({"helper"}),
        "helper": frozenset({"changed"}),
        "clean": frozenset({"stable"}),
        "stable": frozenset(),
    }
    e_direct = Entry(id="direct", url="direct")
    e_helper = Entry(id="via_helper", url="via_helper")
    e_clean = Entry(id="clean", url="clean")
    accepted = frozenset({"changed"})
    declined: frozenset[str] = frozenset()

    expected_stale_ids = {"direct", "via_helper"}

    for order in permutations((e_direct, e_helper, e_clean)):
        _, imports = _imports(graph)
        grown, stale = detect_stale(order, accepted, declined, imports)

        assert {e.id for e in stale} == expected_stale_ids
        # the returned entries are a subsequence of this permutation's own order, compared
        # by id rather than by `order.index(entry)` (an `Entry` has structural `==`, so
        # `index` would silently lean on these three ids happening to be distinct)
        order_ids = [e.id for e in order]
        stale_ids = [e.id for e in stale]
        assert stale_ids == sorted(stale_ids, key=order_ids.index)
        assert "changed" in grown
        assert "helper" in grown  # the cascade: the helper's tree folds into accepted too


def test_detect_cascades_to_a_fixpoint() -> None:
    """Two entries share an unchanged helper; only one of their trees reaches the changed
    module directly. Both must come out stale, and only because the pass is iterated.

    `e2`'s whole tree is just the shared helper `S`, which on its own does not intersect
    `accepted`. `e1` also reaches `S`, plus the actually-changed module `A`. Placing `e2`
    *first* means a single, non-iterated pass over `entries` cannot help it: `e2` is tested
    before `e1` ever grows `accepted` with `S`. Only a second pass, after `e1`'s tree (`{A,
    S}`) is folded into `accepted`, lets `e2`'s tree (`{S}`) intersect it. A `(c)`-style
    snapshot that never grows `accepted` mid-detection would under-count here and leave `e2`
    unstale, exactly the half-reloaded state Algorithm 10 exists to prevent (OD-10).
    """
    graph = {
        "s": frozenset(),
        "e2_url": frozenset({"s"}),
        "e1_url": frozenset({"a", "s"}),
        "a": frozenset(),
    }
    e2 = Entry(id="e2", url="e2_url")
    e1 = Entry(id="e1", url="e1_url")
    accepted = frozenset({"a"})
    declined: frozenset[str] = frozenset()
    _, imports = _imports(graph)

    grown, stale = detect_stale((e2, e1), accepted, declined, imports)

    assert {e.id for e in stale} == {"e1", "e2"}
    # `dependencies` includes its own root (Algorithm 9 Line 5), so each entry's own url is
    # folded into `accepted` too, alongside the shared helper `s`.
    assert grown == frozenset({"a", "s", "e1_url", "e2_url"})
    # entry order is preserved: e2 was passed first and comes out first
    assert [e.id for e in stale] == ["e2", "e1"]


def test_detect_stale_entry_reaching_nothing_changed_is_not_stale() -> None:
    """An entry whose whole tree is disjoint from `accepted` is never marked stale."""
    graph = {"clean_url": frozenset({"stable"}), "stable": frozenset()}
    clean = Entry(id="clean", url="clean_url")
    _, imports = _imports(graph)

    grown, stale = detect_stale((clean,), frozenset({"changed"}), frozenset(), imports)

    assert stale == ()
    assert grown == frozenset({"changed"})


def test_detect_stale_walks_each_entry_tree_once_across_the_fixpoint() -> None:
    """The fixpoint iterates the *membership* test, not the walk.

    On the cascade graph the fixpoint takes three passes (`e1` decides in the first, `e2` only
    in the second, the third decides nothing), yet `imports` is asked exactly as many times as
    one walk per entry costs — an entry's tree depends only on its url and the fixed `declined`
    boundary, never on the growing `accepted`, so re-walking it per pass would be wasted work
    on a graph the size of a real process's.
    """
    graph = {
        "s": frozenset(),
        "e2_url": frozenset({"s"}),
        "e1_url": frozenset({"a", "s"}),
        "a": frozenset(),
    }
    e2 = Entry(id="e2", url="e2_url")
    e1 = Entry(id="e1", url="e1_url")
    declined: frozenset[str] = frozenset()
    calls, imports = _imports(graph)

    _, stale = detect_stale((e2, e1), frozenset({"a"}), declined, imports)

    one_walk_each, walk_imports = _imports(graph)
    trees = [dependencies(entry.url, declined, walk_imports) for entry in (e2, e1)]
    assert {e.id for e in stale} == {"e1", "e2"}  # the cascade did need the second pass
    assert len(calls) == len(one_walk_each) == sum(len(tree) for tree in trees)


def test_detect_stale_keeps_two_equal_entries_apart() -> None:
    """Two entries that compare equal both come out stale, twice.

    Staleness is tracked by position, so duplicates survive; a `set[Entry]` would silently
    collapse them and Phase 3 would rebuild one fiber where the configuration has two.
    """
    graph = {"dup": frozenset({"changed"}), "changed": frozenset()}
    twin = Entry(id="dup", url="dup")
    _, imports = _imports(graph)

    _, stale = detect_stale((twin, twin), frozenset({"changed"}), frozenset(), imports)

    assert stale == (twin, twin)


def test_detect_stale_accepts_an_entry_whose_config_is_unhashable() -> None:
    """`Entry.config` is `Any`, so a real payload (here a `dict`) makes the entry unhashable.

    Phase 2 must still classify it: anything that gathered the stale entries into a `set` would
    raise `TypeError` on the configuration rather than on anything to do with modules.
    """
    graph = {"url": frozenset({"changed"}), "changed": frozenset()}
    entry = Entry(id="e", url="url", config={"servers": [1, 2]})
    _, imports = _imports(graph)

    _, stale = detect_stale((entry,), frozenset({"changed"}), frozenset(), imports)

    assert stale == (entry,)


def test_detect_stale_with_no_entries_returns_accepted_unchanged() -> None:
    """Nothing to detect: `accepted` comes back as it went in and no entry is stale."""
    _, imports = _imports({})

    grown, stale = detect_stale((), frozenset({"changed"}), frozenset(), imports)

    assert (grown, stale) == (frozenset({"changed"}), ())


# --- plan_module_reload --------------------------------------------------------------------


def test_plan_module_reload_expands_dotted_prefixes() -> None:
    """`evict` sweeps every loaded submodule of an accepted name, never a bare prefix match,
    and is always a subset of `loaded`."""
    accepted = frozenset({"pkg"})
    loaded = frozenset({"pkg", "pkg.sub", "pkg.sub.deep", "pkgfoo", "other"})

    plan = plan_module_reload(accepted, (), loaded)

    assert isinstance(plan, ReloadPlan)
    assert plan.evict == frozenset({"pkg", "pkg.sub", "pkg.sub.deep"})
    assert "pkgfoo" not in plan.evict
    assert "other" not in plan.evict
    assert plan.evict <= loaded


def test_plan_module_reload_evict_never_exceeds_loaded() -> None:
    """A name classified accepted that was never actually loaded contributes nothing to
    `evict` - there is nothing in `sys.modules` to delete."""
    plan = plan_module_reload(frozenset({"never_loaded"}), (), frozenset({"other"}))

    assert plan.evict == frozenset()


def test_plan_module_reload_names_parent_attributes() -> None:
    """`parents` maps each evicted dotted name to its parent's name, only when the parent
    itself is loaded, and never for a top-level (dot-free) name."""
    accepted = frozenset({"pkg"})
    loaded = frozenset({"pkg", "pkg.sub", "top"})

    plan = plan_module_reload(accepted, (), loaded)

    assert plan.parents == frozendict({"pkg.sub": "pkg"})
    assert "pkg" not in plan.parents  # top-level: no dot, no parent
    assert "top" not in plan.parents  # not evicted at all


def test_plan_module_reload_swap_is_the_stale_entries_in_order() -> None:
    """`swap` carries the stale entries through unchanged, in the order given."""
    e_a = Entry(id="a", url="a_url")
    e_b = Entry(id="b", url="b_url")

    plan = plan_module_reload(frozenset(), (e_a, e_b), frozenset())

    assert plan.swap == (e_a, e_b)


def test_plan_module_reload_refresh_finder_true_only_for_a_new_name() -> None:
    """`refresh_finder` is `True` exactly when something accepted was never a loaded name
    (a file that appeared), and `False` when every accepted name was already loaded."""
    appeared = plan_module_reload(frozenset({"brand_new"}), (), frozenset({"other"}))
    assert appeared.refresh_finder is True

    already_loaded = plan_module_reload(frozenset({"pkg"}), (), frozenset({"pkg"}))
    assert already_loaded.refresh_finder is False


def test_plan_module_reload_accepts_a_submodule_without_its_package() -> None:
    """An accepted submodule evicts itself and its own subtree, never its package.

    `pkg` stays loaded, so it is the parent whose `pkg.sub` attribute must be cleared, while
    `pkg.sub` is itself the parent named for `pkg.sub.deep` **and** evicted. That overlap is
    the shape `invalidate_caches` has to cope with: a `delattr` on a parent whose own
    `sys.modules` key has already gone has to reach it through the `Backup` instead.
    """
    loaded = frozenset({"pkg", "pkg.sub", "pkg.sub.deep", "pkg.other"})

    plan = plan_module_reload(frozenset({"pkg.sub"}), (), loaded)

    assert plan.evict == frozenset({"pkg.sub", "pkg.sub.deep"})
    assert plan.parents == frozendict({"pkg.sub": "pkg", "pkg.sub.deep": "pkg.sub"})
    assert plan.parents["pkg.sub.deep"] in plan.evict


def test_plan_module_reload_skips_a_parent_that_is_not_loaded() -> None:
    """With no parent object in `sys.modules` there is no attribute to clear, so the evicted
    name is not named in `parents` at all rather than named with a parent U18 cannot reach."""
    plan = plan_module_reload(frozenset({"pkg.sub"}), (), frozenset({"pkg.sub"}))

    assert plan.evict == frozenset({"pkg.sub"})
    assert plan.parents == frozendict()


def test_plan_module_reload_leaves_a_declined_module_loaded() -> None:
    """Algorithm 9 stops at `declined` (Line 4), so a declined submodule of an accepted package
    is not evicted with it, nor is anything beneath it. A module accepted beneath a declined
    package still is."""
    loaded = frozenset({"pkg", "pkg.state", "pkg.state.deep", "pkg.other", "lib", "lib.new"})

    plan = plan_module_reload(
        frozenset({"pkg", "lib.new"}), (), loaded, declined=frozenset({"pkg.state", "lib"})
    )

    assert plan.evict == frozenset({"pkg", "pkg.other", "lib.new"})
    assert plan.keep == frozenset({"pkg.state", "lib"})
    assert plan.restart == frozenset()


def test_a_changed_external_asks_for_a_restart_and_is_not_evicted() -> None:
    """Paper lines 3491-3492: an external cannot be hot-replaced and triggers a full restart."""
    _, imports = _imports({"native": frozenset()})
    classification = classify_modules(frozenset({"native"}), frozenset({"native"}), imports)

    plan = plan_module_reload(
        classification.accepted, (), frozenset({"native"}), declined=classification.declined
    )

    assert plan.evict == frozenset()
    assert plan.restart == frozenset({"native"})


# --- the three phases together -------------------------------------------------------------


def test_phases_compose_and_every_stale_entry_is_evicted() -> None:
    """`classify` → `detect` → `plan` over one graph (§2.7's phase order).

    `lib` changed; `vendor` is external. `app` imports `lib` which imports `vendor`, and
    `other` imports only `vendor`. So `app`'s entry is stale and `other`'s is not, and the plan
    evicts `app` as well as `lib` — the entry's own module, which Algorithm 10 Line 6 re-imports
    and which would otherwise come back out of `sys.modules` unchanged. That is what
    `detect_stale` returning the **grown** `accepted` is for: Phase 3 must evict every stale
    entry's own url, and the only thing that puts it in `accepted` is Line 14's fold.
    `vendor`, declined, is never evicted however many entries reach it.
    """
    graph = {
        "app": frozenset({"lib"}),
        "lib": frozenset({"vendor"}),
        "vendor": frozenset(),
        "other": frozenset({"vendor"}),
    }
    e_app = Entry(id="app", url="app")
    e_other = Entry(id="other", url="other")
    _, imports = _imports(graph)
    loaded = frozenset(graph)

    classification = classify_modules(frozenset({"lib"}), frozenset({"vendor"}), imports)
    grown, stale = detect_stale((e_app, e_other), classification.accepted, classification.declined, imports)
    plan = plan_module_reload(grown, stale, loaded, declined=classification.declined)

    assert classification == Classification(accepted=frozenset({"lib"}), declined=frozenset({"vendor"}))
    assert stale == (e_app,)
    assert plan.evict == frozenset({"app", "lib"})
    assert {entry.url for entry in plan.swap} <= plan.evict
    assert "vendor" not in plan.evict
    assert plan.refresh_finder is False
