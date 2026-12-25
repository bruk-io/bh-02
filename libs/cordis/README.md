# cordis

Composition whose parts can be added, replaced and removed while the program runs, with every
change undone in the right order when it is reversed. A Python 3.15 asyncio port of the Cordis
API of **"A Programming Paradigm for Spatiotemporal Composability"** (Shi, Zhang, Cui,
arXiv:2608.25512).

cordis knows nothing about agents, models, tools or user interfaces; `bh-02` is one harness
built on it. This file is the design doc against the paper's own definitions: the one authoring
rule, the concepts and the paper construct each realizes, what the port guarantees and what it
leaves to the author. [`DESIGN.md`](DESIGN.md) beside it is the implementation contract — every
public name with its signature (§1), each algorithm line by line (§2), the module layout and the
gate rows (§3), the test plan (§4). Where this file and `DESIGN.md` disagree, `DESIGN.md` wins.

The API is the paper's. Where the paper's own text is contradictory the port follows the proved
part and names the slip: `DESIGN.md` §0 is the eight such rulings with their citations.

## The rule

**A component is an async generator that yields inverses.** It is handed a `Context` and its
`config`, it performs what it needs through the context, and each value it yields is the inverse
of what it just installed. The runtime performs every effect and applies every inverse; the
author performs neither.

```python
from collections.abc import AsyncIterator
from cordis import Inverse, Key, component

PRICES: Key[PriceBuffer] = Key("recent_prices")
FEED: Key[Feed] = Key("feed")


@component(inject=(FEED,), provide=(PRICES,), name="price_feed")
async def price_feed(ctx, config: FeedConfig) -> AsyncIterator[Inverse | None]:
    sub = ctx[FEED].subscribe(config.symbol)  # a declared coeffect, read through Algorithm 6
    yield sub.unsubscribe  # the inverse of the line above
    buffer = PriceBuffer()
    ctx.set(PRICES, buffer)  # a provision; its own inverse is registered
    yield None  # a stage that installs nothing
```

Three things that rule fixes, each of them a definition in the paper:

- **`inject` is `d` and `provide` is `p`** (Definition 48). A component declares the keys it
  reads and the keys it binds; `ctx.set` at a key outside `p` raises `UndeclaredProvision`, and
  `ctx[k]` at a key outside `d` raises `UndeclaredAccess`.
- **A yielded value is `g`, the inverse** (Definitions 8/17), sync or async, `None` for a stage
  that installs nothing. Recovery is **LIFO**: the newest inverse runs first (R-A).
- **`ctx.effect` is the one primitive** (paper line 3047). `ctx.set` and `ctx.use` are
  `ctx.effect` calls, so a provision and a child are tracked and reverted exactly as a
  hand-written effect is, and a component yields **only its own** inverse — yielding one for a
  `set` or a `use` would unwind it twice.

A plain function, an `async def`, a sync generator and an async generator are all accepted
(`Effect`): the first three are Definition 19's degenerate one-step iterators, and all four go
through one guarded loop (Algorithm 1).

## Concepts

**Runtime** (`cordis.Runtime`) — the registry `F_γ` and the one mutable store (Definition 50).
It owns every live fiber, performs every transition, and is the only thing that spawns a task.
`settle()` returns at a `quiet` state (Definition 53 eq. 49), `idle()` awaits owned background
work and re-raises the first failure, `shutdown(grace=…)` retires the root's children and
cancels a load still running after the grace - never anything that is reverting, so a teardown
that hangs is left UNLOADING, along with every provider waiting on it.

**Key** (`Key[V, M]`, Definition 19) — a name, equal to another by `name` alone. A key carries its
value type, its declared metadata type, an optional `≃_k` (`eq`, Definition 31: the equivalence
up to which values at that key are compared) and a `commutative` flag (Definition 46's witness,
*declared*, never checked).

**A provider and a consumer must share one `Key` object.** Each object draws its own diagonal
realm (Definition 24), so two that each write `Key("db")` compare equal and never link, with no
error: the consumer stays INACTIVE. A family of plugins that may not import each other keeps its
keys in a library they all import, and `cordis.loader` refuses two objects of one name. §6.6's
key collision is real and the model does not prevent it: two unrelated components sharing a key
link.

**Realm** (`Realm`, Definition 24) — what a key resolves *through*. `ρ` maps a key to a realm and
a key outside `dom(ρ)` resolves to its own; `ctx.isolate(key, realm)` derives a context at which
that key resolves elsewhere, so a subtree's binding shadows the host's for its own consumers and
nobody else's. Two keys sharing a realm share one binding. Provision disjointness is per
`(key, realm)` **pair**, so two realms can provide one key independently.
`ctx.seal(expose)` isolates every key but the exposed ones, keys nothing has named yet among
them: what is used on it reads none of the outer bindings, by `ctx[k]` or `ctx.get(k)`, and
provides beside them. Algorithm 6 climbs to an ancestor's binding only where the ancestor
resolves the key to the accessing context's realm (`DESIGN.md` §2.6). It is how a composition is
wired, not a sandbox: `ctx.host` and `ctx.fiber.parent` are still reachable.

**Binding** (`Impl`, Table 2) — one record per binding, held by reference in the store slot and
in every dependent's `committed` view (R-C), so a dependent reads the provider's value *through*
the record rather than off a copy taken at commit time.

**Coeffect** (Definition 29) — a key is a pair `(𝒱_k, 𝒜_k)`: a value type and the operations the
bound value publishes. `coeffects.apply_operation` is eq. 31's lift of an operation to the store.
No `Context` method invokes it — see **What is not here**.

**Component** (`Component[C]`, Definition 48) — `(d, p, e)` plus a name and an optional `update`
hook. A value with no state of its own; it never touches the runtime.

**Fiber** (`Fiber`, Definition 49) — a component *running*: `⟨d, p, e, π, σ, τ, θ⟩` with a
target, an accumulator and a committed view. `θ` has **exactly four** states — INACTIVE, LOADING,
ACTIVE, UNLOADING. A failed fiber is INACTIVE carrying an `outcome` (R-G); `FAILED` is a derived
label `Inspection` renders, not a fifth state, because a fifth would make a failed fiber
unremovable and its only exit is a revision.

**Target** (`target_n(γ)`, Definition 53) — the uid map a fiber's declared keys currently resolve
to, or `NoTarget` (⊥) when the fiber is retired or its environment is unsatisfied. ⊥ is a
sentinel, tested with `is`: `inject={}` yields the target `frozendict()`, which is falsy and
real.

**Context** (`Context`, Algorithms 2/4/6) — a fiber's view. `ctx[key]` resolves through the frame
chain, `ctx.get(key)` never fails, `ctx.set` provides, `ctx.use` instantiates a child,
`ctx.isolate`/`ctx.seal`/`ctx.intercept` derive. A derived context **overlays** its parent's realm,
delimiter and metadata tables rather than copying them, so a realm or tag written on an ancestor
after a child was derived is visible from that child (eq. 64) — which is what Algorithm 7's
delimiter mechanism rests on. The store is shared: a `set` on a derived context is visible
through the parent at the same realm. Metadata is merged with `⊕_k`
from the root down at each read, so an intercept adds to what encloses it and a later change to an
ancestor's still applies. The access function is the one of the key the binding was installed
under, whichever `Key` of that name reads it.

**Entry, Tree, Loader** (Definition 81, §5.2.1) — an entry is `id`, `url`, `isolate`,
`intercept`, `config`, `disabled`; a tree is entries and named children. `cordis.composition`
reconciles two entries into a tuple of `Change`s by a five-way per-field dispatch, and every
member of `Change` has exactly one `Loader` member that applies it. `group` and `include` are
ordinary components resting on the instantiation primitive (paper line 3387).

**Inspection** (`Inspection(runtime)`) — the read-only view: one `FiberInfo` per row, the live
bindings, `quiet()`, and `explain()` for an operator. It labels a fiber carrying an outcome
FAILED and agrees with `calculus.quiet` by construction.

**The calculus** (`cordis.calculus`, `cordis.trace`) — the rules as data: ten `Rule`s (the nine
of §4.2 plus §4.4 Failure's `L-Divert-Fail`), an immutable `State`, `applicable`/`apply_step`,
Definition 63's `well_formed`, the three equivalences `≃`/`≃_K`/`≃_S`, and histories as values
(`Trace`, `replay(skip=)`, `transpose`, `delete_episode`, `canonicalise`, `bound`,
`writes`/`table1`). It is the oracle `tests/test_cordis_invariants.py` checks the shell against,
and it reuses `decisions`' predicates, so the two cannot disagree about a decision's content —
only about how the state is threaded.

## Guarantees

Each of these is a theorem of the paper, asserted in `tests/` against this implementation:

- A fiber activates only when every declared key is bound, its provider's episode **strictly
  brackets** its own, and it reads the same bindings for as long as it is loaded — its own
  teardown included (**Theorem 70**).
- LOADING is one contiguous, never-re-entered span against one fixed `ω`, with exactly two exits
  (**Theorem 71**).
- A provider's table cannot move while it is relied upon (**Lemma 67**).
- Unloading applies every tracked inverse, newest first, and leaves the fiber's table empty
  (**Theorem 68**, **Corollary 69**) — exactly the counterfactual history in which the fiber
  never ran, up to `≃_K`.
- No deadlock: a state that is not `quiet` offers some lifecycle rule, and every maximal
  lifecycle sequence quiesces within `(K+3)(V(n)+1)` steps per fiber (**Theorem 73**), given
  acyclic `≺` and finitely many fibers.
- Confluence: the same orchestration inputs under any interleaving reach `≃_K`-equal stores up
  to a renaming of fiber names (**Theorem 80**) — over total, never-failing components, because
  "confluence excludes failed fibers, and has to".
- Well-formedness is preserved by **every** step, not only at quiescence (**Theorem 64**), and
  each step writes only the fields Table 1 permits it (**Lemma 59**).
- A failure installs nothing, leaves siblings running, is never retried, and its only exit is a
  revision (§4.4).

`tests/test_cordis_invariants.py` is where those are checked over seeded random histories rather
than over one scenario — Theorems 70 and 71 there as properties of every episode a run produced,
beside the live scenario readings of them (and of Lemma 67) in `tests/test_cordis_ordering.py`.
**Run it after any change to `registry.py`, `context.py`, `fiber.py` or `engine.py`.** Two
cautions it states in its own docstring and a reader should know first:
`settle()` is the fiber-level transition barrier and does **not** guarantee store stability, so
anything reading the store or the ledger awaits `idle()` too; and the asyncio-versus-calculus
pass is an **extrapolation** — the theorems quantify over rule sequences, and the shell's trace
is one such sequence only insofar as the conformance test establishes it.

## How authors add

**A capability** is a key, a component that binds an implementation under it, and consumers that
declare it. The consumer declares the key in `inject`; the provider imports nothing from it.

```python
GIT: Key[GitClient] = Key("git")
SUBPROCESS: Key[Subprocess] = Key("subprocess")


@component(inject=(SUBPROCESS,), provide=(GIT,), name="git")
async def git(ctx, config: GitConfig) -> AsyncIterator[Inverse | None]:
    client = GitClient(config.binary, ctx[SUBPROCESS])
    await client.open()
    ctx.set(GIT, client)  # the provision registers its own inverse
    yield client.close  # this iteration's inverse: what the open installed
```

**A shared collection** is the paper's broker (§6.2): one component binds the registry, and each
contributor registers into it and yields the remover. Nothing depends on a contributor, so
contributors come and go without reloading anyone — and the registry's key must be
**commutative** (Definition 44), each registration naming an entry of its own, or withdrawing
one disturbs another.

```python
TOOLS: Key[ToolRegistry] = Key("tools", commutative=True)  # Definition 46's witness, declared


@component(inject=(TOOLS,), name="git_tool")
async def git_tool(ctx, config: None) -> AsyncIterator[Inverse | None]:
    yield ctx[TOOLS].register(git_status)  # register returns its own remover
```

**A value is not a component.** A callable is a plain function bound by a component that supplies
its dependencies, which is also how a family of callables gets one lifetime.

**Per-key static types** are `Deps`/`Dependency` (§6.4, which names Python's descriptor protocol
by name): a `Deps` subclass declares one `Dependency` per key, `cls.keys` is what
`@component(inject=…)` reads, and `deps.port` is statically an `int`. The canonical surface stays
`ctx[key]`.

**Testing** a component needs no runtime. `cordis.testing.drive(component, config, **provided)`
runs its `apply` against a stub context with the named keys pre-bound — resolved against the
component's own `inject` by key *name*, never minted as fresh keys — and hands back a `Driven`:
the inverses it yielded (newest first), the bindings it was given, the components it asked
`ctx.use` for (none of them instantiated), the exception an iteration raised, and `revert()` to
apply the inverses in LIFO order. `step_through` takes one iteration at a time, for a test that
needs to interleave at the boundary L-Divert's abort alternative falls at; it is synchronous, so
it drives the two synchronous `Shape`s and refuses the two that need an `await`.

```python
driven = await drive(git, GitConfig(binary="git"), subprocess=FakeSubprocess())
assert driven.raised is None
await driven.revert()
```

**Extending the framework** happens in one way: a new effect, which is a callback handed to
`ctx.effect`. There is no plugin seam below that, by design.

## Layout

Twenty modules in three chains, each with a pure bottom that the import-boundaries gate in
[`pyproject.toml`](pyproject.toml) proves imports nothing owning a task. `CLAUDE.md` here is the
code layout and the gate; `DESIGN.md` §3 is the authoritative table.

```
the calculus   errors <- keys <- effects <- model <- coeffects <- decisions <- calculus <- trace
                                                  <- component <- authoring
the runtime    errors <- effects <- engine <- fiber  \
                                    model <- context  >- registry <- loader <- hmr
                                                                           <- inspection
the composition  keys <- model <- composition <- modules
```

The public surface outside cordis is `cordis`, `cordis.loader`, `cordis.composition` and
`cordis.testing`; everything else is internal and reachable through `cordis/__init__.py`'s
re-exports.

Python 3.15, no runtime dependencies: the code uses `frozendict` and `sentinel` (PEP 661),
unparenthesised `except A, B:` (PEP 758) and unquoted forward references (PEP 649).

## What is not here

A tool registry, model-facing projections, a session log, an agent loop, a policy seam over
effects: those are a harness's concerns. Anything outside cordis observes the runtime through
`Inspection(runtime)`.

**Three standing author obligations.** The paper states each of them as an obligation discharged
where a definition is written rather than checked where it is used, and the port checks none of
them. They are the hypotheses the theorems above rest on, so an author who does not meet one
loses the guarantee silently — no error is raised and no test here can catch it.

1. **The inverse witness is unchecked.** "The callback supplies an inverse, and that the inverse
   reverts the effect it accompanies is an obligation on the component author rather than a
   property the runtime verifies" (paper lines 3055–3057). A wrong inverse raises nothing and
   leaves the wrong state; Theorem 68 — recovery exactness, and so every claim that unloading
   restores what loading changed — is where the calculus appeals to it.
2. **The commutativity witness is unchecked.** A key is *witnessed* when it carries a proof that
   its operations commute (Definition 46, line 1461); `Key(commutative=True)` **declares** that
   proof and nothing verifies it. Theorems 43 and 47 supply independence from it. The division is
   the paper's: a table whose each registration takes an entry of its own is commutative, an
   ordered chain is not, and an allocator divides by whether the handles it publishes are
   compared by equality (lines 1470–1489).
3. **Confinement is unchecked, because the lift is not exposed.** Definition 29 types an
   operation of `k` on `𝒱_k`, and "typing an operation of `k` on `𝒱_k` is what confines it to the
   binding at `k`: the lift reads and writes that binding and leaves every other key as it
   stands" (lines 1079–1080). The port ships that lift — `coeffects.apply_operation`, eq. 31 —
   and **no `Context` method invokes it**, because Table 2 has no such member and the public API
   is the paper's. `ctx[key]` therefore hands back the raw value, so an author who mutates a
   mutable bound value directly performs an unconfined, untracked write: Definition 55's
   confinement, Lemma 57, and the hypotheses of Theorems 43, 47 and 68 are all silently unmet.
   Move a bound value only by an operation the key publishes, and bind immutable values where
   you can. Exposing `ctx.perform` is X-9 in `DESIGN.md` §7 and is the one place the port would
   add to the paper's surface.

**Deliberately not built** (`DESIGN.md` §7, each with its reason): an observation stream
(`Runtime.events`, X-2); load-time cycle reporting (X-3) — a dependency cycle leaves the involved
fibers INACTIVE for ever with no error, which §6.5 states is the required behaviour and not a
defect to special-case; an opt-in totality check (X-4); consumer-side structural contracts
(X-5) — which the package this replaces had, so dropping it is a visible regression; key
namespacing (X-6); and concurrent inverse application (X-10), which Definition 18 and Theorem 16
rule out as a default.

**There is no backwards compatibility** with the package this replaces: no name, shim,
translation or test survives (R-F). The `Effect`/`bind`/`acquire`/`enter`/`background`/`observe`/
`Row`/`State`/`Performer`/`drive` vocabulary is gone; what a program needs on top of the paper's
API (layer files, plugins by name, lifecycle events) is
[`cordis-helpers`](../cordis-helpers/README.md).
