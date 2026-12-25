# cordis

`README.md` here is the design doc (the concepts, each with the paper definition it realizes, the
guarantees and the three standing author obligations); `DESIGN.md` is the implementation
contract — every public name and signature, each algorithm line by line, the module layout, the
gate rows, the test plan. **Read `DESIGN.md` before any non-trivial change**, and §2.5a before
touching `registry.py`. This file is what neither says: how the code is laid out to keep that
design true, and the nine things a reviewer reaches for that are wrong here.

## Layout

Twenty modules in three chains, each with a pure bottom the gate proves imports nothing that
owns a task (`DESIGN.md` §3, which is the single source for the `allow` table in
`pyproject.toml`):

```
errors <- keys <- effects <- model <- coeffects <- decisions <- calculus <- trace   the calculus
                                   <- component <- authoring
errors <- effects <- engine <- fiber  \
                     model <- context  >- registry <- loader <- hmr                 the runtime
                                                            <- inspection
keys <- model <- composition <- modules                                             the composition
```

- **The shell is three files** — `fiber.py`, `context.py`, `registry.py` — and `registry` is the
  only one with concrete edges to the other two. `fiber` and `context` sit side by side with no
  edge between them: a `Fiber` reaches its runtime through `model.HostLike` and its context
  through `model.ContextLike`, and `Context.use` constructs no `Fiber` because
  `HostLike.instantiate` does. **No `TYPE_CHECKING` import anywhere** — the gate counts one as
  an edge, which is also why `Component.apply` is typed `Callable[..., Effect]` rather than
  naming `Context`.
- **`model.py` defines no behaviour at all** — not one function body. That is what lets it sit
  beneath `coeffects` while naming the shell's shapes, and it is why it needs no purity-budget
  entry.
- **Every decision is a pure function in `decisions`/`coeffects`/`effects`/`composition`, with
  its imperative half in the shell.** Algorithm 5's `decide_refresh` → `Runtime.refresh`,
  `decide_reload_exit` → `Runtime.reload`, `decide_unload_exit` → `Runtime.unload`; Algorithm 3's
  `candidates`/`realm_test` → `Runtime.notify`; Algorithm 6's `resolve_access` →
  `Context.__getitem__`; Algorithm 7's `plan_isolation`/`plan_splice`/`affected` →
  `Loader.patch_isolation`. Keep a new rule in that shape.
- **`calculus.py` and `trace.py` are the oracle, not a second implementation.** `calculus` reuses
  `decisions`' predicates rather than restating them, so the model and the shell cannot disagree
  about a *decision* — only about how the state is threaded, which is what
  `tests/test_cordis_invariants.py::test_shell_conforms_to_the_calculus` checks. A new premise
  belongs in `decisions`, called from both.

## Algorithm 5, line by line, against the rule each line realizes

`DESIGN.md` §2.5a, reproduced here because it is `registry.py`'s review contract: it is what
makes the shell checkable against `calculus.py` by reading rather than by running. **Moving one
of these lines is a semantic change even when the tests still pass** — several of them are
ordering claims no endpoint assertion can see.

| Alg 5 | Rule | Why its position is load-bearing |
|---|---|---|
| L2 | — (`target(γ, n)`, Definition 53) | a pure recomputation; writes nothing |
| L3 | — | idempotence, which is what lets `notify` hand `refresh` the whole registry |
| L4 | — (Definition 49's `target` field) | **unconditional** once L3 passes: Lemma 59(5) permits the write, and §4.4's "`quiet` admits a failed fiber whatever its target view" has content only if a failed fiber's target is still recomputed (**R-H**) |
| L5 | the inertia restriction on L-Divert | a transition in flight is not joined by a second; it observes the new target at its own exit |
| L6–8 | **L-Begin** | only from INACTIVE, only on a non-⊥ target, and "read as requiring an error-free fiber" — which is why `failed` suppresses this branch and **not** L4 |
| L10 | **L-Leave** | the tag is written **before** the task exists, so the fiber leaves `σ_γ` and dependents recompute before any inverse is scheduled |
| L13–14 | **L-Begin's `ω`** | one synchronous await-free block, against the target `divert` **passed in** rather than re-read: `ω` must be the resolution the decided target was computed against. A `resolve` of `None` here is **no L-Begin at all** — INACTIVE, ⊥ recorded, `inertia` cleared |
| L15 | **L-Iter** / **L-Finish**, the guard failing at a boundary ↦ **L-Divert** | the landing alternative at iteration granularity; `execute` is the one engine, parameterized by its guard, and it drives **all four** `Shape`s through one guarded loop |
| L15, a raise | **L-Divert-Fail** | L-Divert with the target-view premise dropped, "the iteration rather than the environment choosing the abort" |
| L16 | the accumulator write of L-Iter/L-Finish/L-Divert | **a no-op in the port**: `execute` folds each inverse onto `fiber.dispose` as it is produced, so the write the paper does here at the end is already done — unconditionally, and interleaved with nested effects' disposes in creation order. The property L16 exists for (a diverted reload still carrying its partial inverses) then holds under cancellation as well as under a raise |
| L17–20 | L-Finish landing with `target = ω` | ACTIVE, then L19's notify lets dependents see the new bindings; L20 clears inertia *after* the notify, so a dependent's `refresh` sees the transition as finished |
| L22–23 | **L-Divert** → **L-Leave**, chained | the inter-transition chaining of §4.4, with no idle tick between them |
| L25 | **the guard on L-Unload** | the drain sits ahead of the whole recovery, never inside one inverse |
| L26 | **L-Unload**'s `g(γ) = δ` | LIFO and sequential |
| L27–28 | L-Unload's writes | reset then discard, both **after** L26, so a teardown stage can still read `ctx[key]` |
| L29–34 | **L-Unload**'s destination, and the mutual chaining | the exit chooses INACTIVE or an immediate L-Begin; it never declines to recover |
| L25–34, a drain raise or a cancellation | **L-Unload still reaching its destination** | the drain is `return_exceptions=True` and L26–34 sit in an await-free `finally`: UNLOADING is left by L-Unload alone and must be able to end (Theorem 73(2)), so nothing may escape leaving `inertia` set |

## Things a reviewer reaches for that are wrong here

- **`asyncio.TaskGroup` must not carry the lifecycle.** A transition routinely outlives the
  scope that spawned it, and a `TaskGroup` cancels its siblings when one child raises, which
  §4.4 forbids outright ("the failure likewise stays on the fiber rather than propagating to its
  parent, leaving siblings running"). `Runtime.spawn` keeps an owned task set instead, and
  `spawn_transition` is the only thing that moves the quiescence count — so `settle()` is exact
  rather than polling, and a transition that ends by starting another is accounted for before
  the count is re-read.
- **The accumulator is a tuple, not a composed closure.** A closure chain recurses once per
  inverse: 2000 tracked effects raise `RecursionError` before the first inverse runs, so a
  long-lived fiber could never be torn down at all.
- **⊥ is `NoTarget`, a sentinel.** Test it with `is`, never by truthiness (an empty target is
  falsy but real) and never as a bare name in a `match` case, where it captures anything.
- **Recovery is LIFO-sequential**, never `gather`: a concurrent unwind is X-10, off by default,
  and the regression test is written so that turning it on unconditionally fails.
- **`decide_refresh` does not branch on the target alone**, and the `installed` argument is not
  redundant. Algorithm 5 Lines 6-11 as printed branch on `target ≠ ⊥`, but Lines 6-8 are L-Begin
  (premise `θ = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`) and Lines 9-11 are L-Leave (premise `θ = 𝖠𝖼𝗍𝗂𝗏𝖾`, with no premise on
  the new target), so an **installed** fiber whose target moved leaves service and re-enters
  through Lines 32-34's chain whatever it moved to. Dropping the argument re-opens a second
  L-Begin on a fiber whose episode is still installed, which four public calls reach
  (`DESIGN.md` §11.2).
- **`importlib.reload()` is not used**: it re-executes a module body into its existing namespace,
  which gives no fresh component. Evict, then `importlib.import_module`.
- **A failed fiber is INACTIVE with an `outcome`** (R-G), not a fifth `FiberState`. A fifth
  member would fail O-Remove's `θ_n = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` premise and so make a failed fiber unremovable,
  which would leave §4.4's revision — failure's only exit — unable to run. Every predicate that
  withholds re-entry keys on `outcome is not None`.
- **`Context.use`'s callback tests `fiber.retired` before O-Insert's premise, and both halves of
  that are load-bearing** (§2.4, found at wave 7 by HMR's rollback). A `Fiber` object exists from
  `host.instantiate` onward while its row does not, so `Loader._retract` can retire a replacement
  a `revise` has only *armed* — the parent's effect is still armed, so `arm`'s guard does not stop
  the callback. Inserting then is not O-Insert's conclusion (which writes `τ = ⊥` at a fresh name,
  paper line 2117) but Lemma 62(2)'s vestigial row, holding a provision claim `_retract` already
  decided not to O-Remove. Reading the premise first is wrong too: the retired fiber's keys are
  free for the window's next claimant, so a conflict there would send a healthy parent down
  §4.4's Failure route. Two tests in `test_cordis_context.py` pin each half.
- **`Loader.patch_isolation` is exempt from the per-step Lemma 59 check, by name** (§2.7): it
  rewrites `d_n`/`p_n` on a live fiber, which Lemma 59(5) forbids, so a per-step check over it is
  specified to fail. `test_patch_isolation_equals_revision` — the two reach `≃_K`-equal stores
  from the same state — is what stands in its place, and
  `test_cordis_invariants.py::test_shell_conforms_to_the_calculus` names the exemption so
  removing it is a visible change.

## The gate

cordis keeps its own `[tool.pypeeker]` in `pyproject.toml` here, run by `scripts/arch-check`:
`import-boundaries` (the three chains, `strict = true`, so a new module needs a row or the gate
fails), `no-impure-functions` (the budget — prefer the decide split over lengthening it),
`no-hidden-global-mutation` (two entries: Algorithm 10's cache transaction),
`import-time-side-effects` (zero budget: the uid allocator, the registry and the store are all
`Runtime` instance fields), `init-reexport-only`, `under-exposed-access` and
`over-exposed-module-symbol`. `under-exposed-access` binds cordis's own tests, so **no test
reads a `_name`**: the §1.4 sharing rule is asserted through public behaviour only, and a test
that needs something reaches it through the public API or the API grows.

## Green for this member

Every module and every suite is built; all four commands below pass. Not `scripts/check`: this
package was replaced wholesale, so the call sites outside cordis do not resolve and the root gate
reports findings before any line here is wrong (`DESIGN.md` §5.0). Green is:

```
uv run pytest libs/cordis -q
MYPYPATH=libs/cordis/src uv run mypy --explicit-package-bases libs/cordis/src libs/cordis/tests
cd libs/cordis && PYTHONPATH=../.. uv run pypeeker index src tests && PYTHONPATH=../.. uv run pypeeker check --strict
uv run ruff format --check libs/cordis && uv run ruff check libs/cordis
```

The first, second and fourth run from the repository root; `../..` in the third is that root,
reached from `libs/cordis`. Four things about those spellings, each of which fails when dropped:

- `MYPYPATH=libs/cordis/src` is what maps `libs/cordis/src/cordis/x.py` to `cordis.x`. Without
  it mypy finds each source file twice — as `cordis.x` through the installed editable package and
  as `libs.cordis.src.cordis.x` from the path — and stops before checking anything.
- `PYTHONPATH` is what imports the gate's `plugins` entry, `pypeeker_rules.apps`, which lives at
  the repository root. `scripts/arch-check` sets it itself.
- `pypeeker check` has no `--config` flag (it reads the nearest `pyproject.toml`, hence the `cd`)
  and does not build the index, so the `index` call is load-bearing: against a missing index,
  `check` passes silently.
- `check --strict` exits 1 on `over-exposed-module-symbol` for every public name no other module
  and no test calls, because only a re-export from `cordis/__init__.py` exempts a name (a
  module-level `__all__` does not). It now reports none: every such name either acquired a
  consumer or is one of the entries in that rule's `allow` list, each of which carries the reason
  it can never acquire one — an `@overload` declaration, a component named by url in a
  configuration, a `model` protocol that is implemented rather than called, or a paper
  precondition this phase does not raise. Add a name there only with that kind of reason written
  beside it, and do not take a `--baseline`.

On a fresh checkout of this branch, `import cordis` can fail even after `uv sync --all-packages`:
a sync run while `src/cordis/` held only `py.typed` installs an editable wheel with no `.pth`,
and later syncs then see nothing to do. `uv sync --all-packages --reinstall-package cordis` fixes
it. Also expect `uv run mypy` over the root `[tool.mypy] files` to report errors outside this
member until the migration phase (call sites on the old API) — that is `DESIGN.md`'s R-F, not
damage.

## The suites, and which one to run after what

Twenty test modules, each named `test_cordis_*` so pypeeker's path-under-`tests/` module naming
cannot merge one with another member's. `DESIGN.md` §4 is the full map; three facts worth having
before you pick one:

- **`tests/test_cordis_invariants.py` is the centre.** It drives the live runtime with seeded
  random orchestration inputs, captures the run as a `trace.Trace`, and checks the §4.3 results
  against it. Run it after any change to `registry.py`, `context.py`, `fiber.py` or `engine.py`;
  it is the suite that catches an ordering defect no scenario test states.
- **The catalogue is partitioned and which fixture a property runs against is part of the
  property** (`tests/cordis_catalogue.py`, `conftest.py`'s four fixtures): `CONFLUENT` for
  Theorem 80 and Lemma 79, `PARTIAL` for Lemma 77's negative case, `FAILING` for the §4.4 suite
  and for confluence restricted to non-failed fibers, `CYCLE` for §6.5. Neither Theorem 73 nor
  Theorem 80 is assertable over `CYCLE` — acyclicity is a *hypothesis* of both, so a cycle
  removes the guarantee rather than falsifying it. `_bad_inverse` in `FAILING` leaks its acquire
  by construction, so no assertion over that partition may be a global `Ledger.balanced()`.
- **Scheduling-order assertions are forbidden** in the invariants suite: the rules are
  nondeterministic and only the quiescent result is order-independent. `settle()` is the
  fiber-level barrier and an armed `ctx.effect` iterator is deliberately not counted, so
  anything reading the store or the ledger awaits `idle()` as well.
