# libs/cordis — a Python port of the Cordis API (arXiv:2608.25512)

Angle: **paper-shaped decomposition**. `ctx.effect` is the one primitive every other operation
reduces to (§5.1.1, line 3047); each of Algorithms 1–10 is traceable to one pure decision plus one
shell function; `Context` is a real object passed to `component.apply` (Algorithm 4, Line 9).

Verified against the paper directly: Table 2 (lines 2993–3033), Algorithms 1–10 (lines 3065, 3124,
3151, 3200, 3226, 3316, 3441, 3497, 3533, 3562), Definitions 8/9/12/17/18 (lines 567–781),
Definitions 19–29 (822–1087), Definitions 48–56 + Lemma 57 (1576–1982), the nine rules
(1747–1878), §4.3's metatheory (2060–2600), §4.4 Extensions (2876–2964), §5.1.3's ordering
paragraph (3270–3303), §5.2.1 (3355–3478), §5.2.2 (3481–3580), §6.4 (3819–3821), §6.6.

**This is the final design.** It is self-contained: an implementer is handed this document and one
unit of §5 and needs nothing else — not the paper, not the two runner-up designs, not the review
verdicts. Where the paper's own text is contradictory or silent, §0 and §6 say which reading the
port takes and why; where the port deviates from a printed algorithm line, the deviation is named
at the line (§2) rather than left for a reader to notice.

How to read it: **§0** is the eight rulings everything else rests on; **§1** is every public name with
its paper construct; **§2** is each algorithm's realization, with §2.5a the line-by-line refinement
map that is `registry.py`'s review contract; **§3** is the twenty modules, their gate rows and the
purity budget; **§4** is the test plan and the theorem→test matrix; **§5** is nineteen units in
seven waves, with §5.0 defining what green means in this phase; **§6** is what the owner must still
rule on; **§7** is everything deliberately *not* built; **§8** records how the review round's
issues were disposed of, including the two places the design chose between two offered fixes.

---

## 0. Rulings this design takes as settled, with their citations

| # | Ruling | Authority |
|---|---|---|
| R-A | **Recovery is LIFO.** Accumulate the new inverse so that it runs *first*. | Definition 18 (eq. 18: accumulator is `φ ∘ g`, new on the right) and its gloss at lines 769–770 ("the accumulator `φ ∘ g₁ ∘ ⋯ ∘ g_k` reverts the effects in LIFO order"); Theorem 16; L-Iter/L-Finish/L-Divert all compose `g ∘ h` (lines 1843, 1846, 1872) with the new `h` on the right; §5.1.3 line 3222 ("unload reverts all tracked effects in LIFO order"). **Algorithm 1 Line 6 (`inverse ← value ∘ inverse`) and Line 17 (`ctx.dispose ← dispose ∘ ctx.dispose`) put the new inverse on the *left*, which under the paper's own stated convention (line 3062: "we write `f ∘ g` for the disposer that runs `f` after `g`") makes the newest inverse run *last* — FIFO** — contradicting line 3063's own conclusion on those same lines. Definition 18 and Theorem 16 are the proved parts; Algorithm 1's operand order is the slip. The port accumulates `acc' = new ⨟ acc` read as "new first". |
| R-B | **In-place realization collapses `(δ, g)` to `g`.** A callback does not return a new context; it mutates the live one and returns only the inverse. | Definition 23 (in-place realization, line 926); Table 2 row `𝔈Γ, ℑΓ → "Effect callback returning / yielding inverses"` (line 2997); the TS reference's `Effect = Disposable \| Iterable<Disposable>`. |
| R-C | **One `Impl` record per binding, held by *reference* in both the store slot and every dependent's `fiber.committed`; `fiber.target` is the uid projection of that map.** A read is a read *through* the shared record, never off a value copied at commit time. | Table 2 glosses `provider_k(γ)` as "**an `Impl`** whose provider fiber is ACTIVE" (line 3018); Algorithm 6 Line 4 returns `fiber.committed[key]` as the answer to an access (line 3320); Algorithm 7 Line 7 dereferences `store[ρ(k)].fiber.ctx[δ_k]` (line 3448), so a store slot carries the providing **fiber**, not a uid; and lines 1829–1830 state the direction outright — "the value a component reads is **reached through the view, since the provider's table holds that value**, and the implementation holds the map in `fiber.committed` and a hash of it in `fiber.target`". `relied`, `quiet` and the target comparison read the **uid projection only** (line 3273: "identifying a binding by its provider rather than by its value"), which is what makes lines 3273–3275 (a replaced provider never compares equal) and lines 3277–3279 (a self-overwrite is not observed) both true at once; an `Impl`-identity digest would satisfy only the first. **Lines 3277–3279 are about the target comparison not firing, not about read visibility** — a provider mutating the value it bound is visible through the shared `Impl` and triggers nothing; propagating a *replacement* is withdraw-and-reinstall, a ⊥ round trip (§2.5). |
| R-D | **⊥ is a sentinel, never a falsy map.** `inject = {}` yields the target `frozendict()`, which is falsy but is a *real* target. Every ⊥ test is `is NoTarget`. | Definition 53 (⊥ when `τ_n ∨ ¬(γ ⊧ d_n)`); Table 2 "⊥ is INACTIVE". The common case — a component with no dependencies — is exactly the one a truthiness test breaks. |
| R-E | **The paper's four §5.1 subsections are not four modules, but the shell is not one module either.** Algorithm 3 → Algorithm 5 → Algorithm 1 → component code → Algorithm 2 → Algorithm 3 is a genuine cycle (`notify` calls `refresh`; `reload` runs `apply`; `apply` calls `ctx.set`/`ctx.use`, which call `notify`/`refresh`). **The cycle is through behaviour, not through types**, so it is broken by three `Protocol`s in a pure bottom module (`protocols.py`: `ContextLike`, `FiberLike`, `HostLike`) and the shell is three files with no edge between two of them: `fiber.py` (Definition 49's record), `context.py` (Algorithms 2, 4, 6) and `registry.py` (Algorithms 3 and 5, the uid allocator, the store, the quiescence barrier). Concrete edges run one way only — `registry → {context, fiber}`, `context → protocols`, `fiber → protocols` — because the two back-edges a naive split would need are protocol calls: a `Fiber` reaches its runtime as a `HostLike`, and `Context.use` constructs nothing, delegating to `HostLike.instantiate`. No `TYPE_CHECKING` import is used anywhere (the gate counts one as an edge). The paper-shaped decomposition still lives in the pure/shell split: every *decision* any of the three takes is a pure function in `decisions`/`coeffects`/`effects`. |
| R-F | **No backwards compatibility.** No name, shim, translation or test from the present package survives. The present `Effect`/`bind`/`acquire`/`enter`/`background`/`observe`/`Row`/`State`/`Performer`/`drive` vocabulary is gone. Migration of `bh-02`, `cordis-helpers`, `examples/warden` is out of scope and the workspace is expected not to import cleanly meanwhile — **which is also why no unit's acceptance may be "`scripts/check libs/cordis` green"**: that command runs every gate over the whole workspace ("the gates always see everything"), and the 42 call sites outside cordis that import `cordis.composition`/`cordis.loader`/`cordis.testing` stop resolving the moment this package is replaced. Green in this phase means `uv run pytest libs/cordis`, `uv run mypy` over `libs/cordis/src` and `libs/cordis/tests` only, and `pypeeker check --strict` against `libs/cordis/pyproject.toml` alone (§5.0). |
| R-G | **A failed fiber's `θ` is `Inactive`.** The error is a separate `outcome` field; `FAILED` is a *derived* view for display and diagnostics, not a member of the lifecycle enum. | Definition 49 eq. 43 has exactly four constructors, and §4.4 Failure (line 2908) is explicit: the fiber "arrives at 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾 having installed nothing (Corollary 69), and **the exit writes the error as an outcome on the fiber**". Table 2 (lines 3014–3015) licenses a FAILED *name* in the implementation, but O-Remove's premise `θ_n = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, Lemma 62's vestigial test and `quiet`'s first clause are all evaluated against that same field — and §4.4 Configuration (lines 2947–2950) makes the revision composite failure's *only* exit. A fifth enum member parallel to INACTIVE would make a failed fiber unremovable, so the design's own stated exit could never run. No predicate reads a state tag for failure. What withholds **re-entry** is the failure's `origin`: `decide_refresh` and `decide_unload_exit` key on `origin == "iteration"`, so a failed inverse does not bar a fiber with a healthy environment for ever (§1.7's `Origin` row). `quiet`'s extra clause keys on `outcome is not None`, a settled fiber carrying any error being quiet, and so does the calculus's L-Begin, which models iteration failures alone. |
| R-H | **A failed fiber's target is still recomputed; `target_view` has no `failed` parameter.** Failure is recorded in `outcome` and withholds *re-entry*, not *recording*. | **A named deviation from Table 2's last row** (line 3031: "failure (Section 4.4) → the error recorded on the fiber, **with its target set to ⊥**"), taken deliberately and cited here rather than left unmentioned. The deviation is justified by §4.4's own sentence two lines earlier (line 2910): "`quiet` admits a failed fiber **whatever its target view**" — a clause with no content unless a failed fiber's target view is still something other than ⊥. The port writes no ⊥ at that exit either: a raise during `reload` is followed by `unload`, `decide_unload_exit` lands INACTIVE on the origin of the outcome, and `fiber.target` keeps what Line 4 last recorded. So the deviation covers the moment of the exit too, not only every later `notify`. Pinning it would also break R-G's mechanism: `decide_refresh`'s whole content is that a failed fiber **records** and never re-enters (Algorithm 5 Line 4 being unconditional once Line 3's guard passes), and `inspection.explain()` renders what a failed fiber *would* be running against, which is the operator-visible value of the ruling. So `decisions.target_view` takes `retired`, `inject`, `realms`, `store` and `active` and **no `failed` flag**, and §4.1's Definition 53 row and `..._decisions.py::test_target_view` are stated to match. |

---

## 1. Public API

Module-by-module. `frozendict` and `sentinel` are 3.15 builtins (PEP 661); `type X = ...` is a PEP
695 alias; forward references are unquoted (PEP 649).

The gated public surface outside cordis stays what the root gate permits — `cordis`,
`cordis.loader`, `cordis.composition`, `cordis.testing` (`pypeeker_rules/apps.py:223`,
`cordis-public-api`). Everything else below is internal to cordis and reachable only through
`cordis/__init__.py`'s re-exports. No root-gate edit is proposed; if the owner later wants
`cordis.hmr` importable by a plugin, that is an edit outside this scope (see §6, OD-11).

### 1.1 `cordis.errors` — the exception hierarchy

| Name | Signature | Paper construct |
|---|---|---|
| `CordisError` | `class CordisError(Exception)` | base |
| `AlreadyProvided` | `class AlreadyProvided(CordisError)`; fields `key`, `realm`, `provider` | Definition 20's `set` precondition `k ∉ dom(σ)`, transported along ρ (Definition 25, line 971). Signalled with no transition (Definition 19 prose, line ~840). |
| `NotProvided` | `class NotProvided(CordisError)`; fields `key`, `realm` | Definition 20's `get` precondition `k ∈ dom(σ)`. **Nothing in the port raises it** — `Context.get` never fails (line 3330) and the mediated path raises `InactiveAccess`/`UndeclaredAccess` instead — so it is kept as a *declaration of the paper's precondition* and is named in §3.3's `over-exposed-module-symbol` allow list with that reason. Without the allow entry it is a finding in U1's own wave, the gate's `src` covering `tests/` too. |
| `ProvisionConflict` | `class ProvisionConflict(CordisError)`; fields `key`, `realm`, `holder`, `claimant` | last premise of **O-Insert**, `∀m. p ∩ p_m = ∅`, read at `(k, r)` pairs (§4.4 Isolation, line 2927) |
| `InactiveAccess` | `class InactiveAccess(CordisError)`; fields `key`, `fiber` | Algorithm 6 Line 5, `INACTIVE_ACCESS` |
| `UndeclaredAccess` | `class UndeclaredAccess(CordisError)`; fields `key`, `fiber` | Algorithm 6 Line 6, `UNDECLARED_ACCESS` |
| `UndeclaredProvision` | `class UndeclaredProvision(CordisError)`; fields `key`, `fiber` | Definition 48's `dom(σ_n) ⊆ p_n`, raised by `Context.set` when `key ∉ fiber.provide`. The reason is line 1663: "the union is well defined because a fiber's own table holds only the keys of its provision, `dom(σ_n) ⊆ p_n` (Definition 48)" — without the check eq. 46's union of the ACTIVE fibers' tables is **not a function**, and O-Insert's disjointness premise, Theorem 70, Corollary 69 and the dynamic `provided` reading all lose their footing. §3 has no registry, so Algorithm 2 has nowhere to write the check; it belongs to the shell. |
| `DeadContext` | `class DeadContext(CordisError)`; fields `fiber`, `state` | `ctx.effect` on a fiber already UNLOADING or INACTIVE, by anything but an armed effect's step still in flight (OD-7, §11.21) |
| `StrayCancellation` | `class StrayCancellation(CordisError)`; fields `where` | a `CancelledError` out of a component's own code while nothing cancelled its task: that code's raise, with the `CancelledError` as `__cause__` (§11.19, §11.22) |
| `ReentrantDispose` | `class ReentrantDispose(CordisError)`; fields `label` | `dispose()` called from inside its own callback would await the task it is part of. Detected **by task identity** — `asyncio.current_task() is task` — before any flag is consulted (§2.1) |
| `UnknownKey` | `class UnknownKey(CordisError)`; fields `name`, `entry` | an entry's `isolate`/`intercept` names a key no loaded component declares (§1.11, errors_in_all: the string→`Key` map must be **total over the entry's named keys and fail loudly**, or a typo in a configuration file silently reassigns nothing) |
| `NotTotal` | `class NotTotal(CordisError)`; fields `fiber`, `missing` | Definition 76 (total on provision) — raised only by the opt-in check, which §7 X-4 does **not** build this phase, so like `NotProvided` it ships as a declaration of the paper's precondition and is named in §3.3's allow list. X-4 removes the allow entry when it is accepted. |
| `RecoveryFailed` | `class RecoveryFailed(BaseExceptionGroup[BaseException])`, with the `(msg, excs)` constructor and `derive` | not in the paper; §2.9. **It derives from `BaseExceptionGroup` and deliberately *not* also from `CordisError`.** `ExceptionGroup`'s typeshed parameter is bounded to `Exception`, so `ExceptionGroup[BaseException]` is a strict-mypy error, and at runtime an `Exception`-derived group refuses a `BaseException` member with `TypeError`; inheriting `CordisError` (an `Exception`) would re-impose exactly that restriction on the group `lifo` builds. The cost is that `RecoveryFailed` is not a `CordisError`, so the one place it is caught (`unload`, §2.5) catches it by name. `lifo` never puts a `CancelledError` in it (§2.9). |

Every message names the key, the fiber and the concrete next step, per the repository convention
(`libs/cordis/CLAUDE.md`, and the existing `AlreadyBound` message as the model):
`"'db' is already provided in realm <r#3> by fiber #7 (plugin 'postgres'). Retire that fiber first, or give this one its own realm with ctx.isolate('db')."`

### 1.2 `cordis.keys` — keys, realms, identities

| Name | Signature | Paper construct |
|---|---|---|
| `Uid` | `type Uid = int` | `n : 𝔑` (Definition 49/50). Atoms: compared only by equality (line 1650). Drawn fresh, **never reused**, from a `Runtime`-instance counter — never a module-level `itertools.count` (that name is in the gate's `extra-impure` list and cordis's `import-time-side-effects` budget is zero). Line 3274 requires non-reuse. |
| `Realm` | `class Realm:` `__slots__ = ("label",)`; identity `__eq__`/`__hash__` | `r : R`, `R ⊇ K` (Definition 24). An opaque atom (§4.4 line 2930: "no rule computes one, inspects its structure, or relates two of them by anything but equality"). The Python-native replacement for JS `Symbol()`. A string or UUID compared structurally would be a *weaker* guarantee. The `repr` carries the label **and** the identity (`<realm db #10917a1d>`), never the label alone — two realms may share a label (an entry isolating `db` locally beside a shared realm named `db`) while the rules tell them apart by nothing but identity, so a label-only rendering names two distinct realms identically in the one error §1.1 quotes. Equality is untouched by this: OD-14 is still "label for diagnostics, identity for equality". |
| `Monoid` | `class Monoid[M](Protocol):` `empty: M`; `def merge(self, left: M, right: M, /) -> M` | `(ℳ_k, ⊕_k, ε_k)` (Definition 26). Laws unchecked (author obligation). |
| `Key` | `@dataclass(frozen=True, slots=True)` `class Key[V, M = None]:` `name: str`; `metadata: Monoid[M] \| None = field(default=None, compare=False)`; `view: Callable[[V, M], V] \| None = field(default=None, compare=False)`; `eq: KeyEq[V] \| None = field(default=None, compare=False)`; `commutative: bool = field(default=False, compare=False)`; `own_realm: Realm = field(default_factory=Realm, compare=False)` | `k : K` with `𝒱_k` (Definition 19) and `ℳ_k` (Definition 26). `own_realm` is **Definition 24's diagonal `ρ(k) = k`, created once at construction** (`R ⊇ K`), so the realm a key outside `dom(ρ)` resolves to is one stable object per key for the life of the process without any late memoisation: the dataclass is `frozen=True, slots=True`, so there is no attribute to cache into and a write through `object.__setattr__` inside `realm_of` would make that function impure in a module §3.2 gives no purity-budget entry. With the field, `coeffects.realm_of` is a pure read (§1.4). Equality is **by `name` only**, which is §6.6's nominal-by-key-identity linking ("a dependency link is established purely by key identity") and what lets a loader entry name a key as a string. `metadata`/`view` realize Definition 27's `σ(k)(d(k) ⊕_k ι(k))` at access time; see OD-5. `eq` is `≃_k` (below). `commutative` is Definition 46's witness, declared by whoever provides the key — §3.4.2 makes it "an obligation on the component providing it" and the port cannot check it, so it is a field, not an inference: a fresh-id table is `True`, an ordered chain is `False`. **One consequence of the two decisions above, found at wave 1 and left standing for U3 and U16 to read:** because equality is by `name` alone while `own_realm` is `compare=False` and drawn per *object* at construction, two separately-written `Key("db")` compare and hash equal but hold **distinct** realm atoms, so `coeffects.realm_of` returns different realms for two keys the rest of the system treats as one and Definition 24's diagonal stops being a function of the key. **"One `Key` object per name, shared" is therefore a load-bearing requirement on every composition**, satisfied by `Loader.keys` handing out the loaded components' own key objects (§1.13) and enforced nowhere else; two modules each writing `Key("db")` silently get two store slots while `inject`/`satisfies` see one key. Pinned as specified in `test_own_realm_is_excluded_from_comparison`. **Amended by §9.5**: the diagonal is *labelled* with the key's own name in `Key.__post_init__`, because an unlabelled `Realm` renders with no label at all and every un-isolated key resolved to one — a §1.1 message-contract gap, not a paper divergence. Nothing else in this row changes. A **third** option neither U1 nor its review enumerated is paper line 950's `R ⊇ K` taken literally — the key used *as* its own realm (`realm_of` returning `realms.get(key) or key`, with `Key` a `Realm` subtype), which makes `ρ` a function of the key by construction and is what the paper's own wording says, line 2929's "the one shared realm is the diagonal `(k, k)`". It was **not** taken at wave 1: it re-types `Store`, `Realms`, `Pair` and every `Realm` annotation across nine stub modules four later waves fill, and `Realm.__slots__ = ("label",)` means a frozen-dataclass subclass never runs `Realm.__init__`, so `label` is unset and the diagnostic `repr` raises — i.e. it reopens the §1.1 message contract too. Nothing implemented observes the inconsistency yet (`realm_of` is a U3 stub), so it is a live choice for U3, not an integration-time rewrite; the two options §1.2 already rejects by name (a process-wide name→realm table, which is also a zero-budget `import-time-side-effects`/`no-hidden-global-mutation` finding, and memoising into the frozen dataclass) stay rejected. |
| `KeyEq` | `type KeyEq[V] = Callable[[V, V], bool]` | `≃_k`, the equivalence Definition 29's operations induce on `𝒱_k` (line 1072). Absent means `==`. Every §4.3 property is stated up to `≃_K` and lines 2416–2419 reject `==` outright: "each binding is restored only up to what its key's equivalence forgets, so a monotone allocator is not rewound, a heap's layout free does not restore". `calculus.store_equiv`/`state_equiv`/`projection_equiv` all take a per-key `eq` lookup; without it the invariants suite would be testing a strictly stronger and sometimes false claim. |
| `Operation` | `@dataclass(frozen=True, slots=True)` `class Operation[V, X, B]:` `name: str`; `act: Callable[[X, V], tuple[V, Callable[[V], V], B]]` | `a ∈ 𝒜_k` typed exactly as eq. 30, `a : X_a → 𝒱_k ⇀ 𝒱_k × (𝒱_k ⇀ 𝒱_k) × B_a` — its first two constituents an effect function on `𝒱_k` witnessed as Definition 8 requires, its third an outcome. |
| `Coeffect` | `@dataclass(frozen=True, slots=True)` `class Coeffect[V]:` `key: Key[V, Any]`; `operations: tuple[Operation[V, Any, Any], ...]` | the pair `(𝒱_k, 𝒜_k)` of Definition 29, completed by `Key.commutative` as §3.4.2's third constituent. Shipped because Definitions 42/44/46 and Theorems 43/45/47 are stated over `𝒜_k`: without an `Operation` type the independence suite has nothing to run on and `commutative` is a witness with nothing to witness. |
| `Pair` | `type Pair = tuple[Key[Any, Any], Realm]` | `(k, r) ∈ K × R`, the key space the realm extension reads the calculus at (§4.4, line 2922) |
| `NoTarget` | `NoTarget = sentinel("NoTarget")` | ⊥ of Definition 53. **Tested with `is`, never in a `match` case** (a bare name there is a capture pattern) — the same discipline as the present `Unsatisfied` (`libs/cordis/README.md:237`). |

### 1.2b `cordis.model` — the shared records and the three shell shapes

**R-E.** The one pure module every other module annotates against: the tables, the view types, the
lifecycle tag, and three `Protocol`s. It defines **no behaviour at all** — not one function body —
which is why it can sit beneath `coeffects` while naming the shell's shapes, and it is what keeps
the §5.1 call cycle from forcing one fat shell file. Its row is `["effects", "errors", "keys"]`.
The protocols are **not** `@runtime_checkable`: they are static shapes, not checks.

| Name | Signature | Paper construct |
|---|---|---|
| `Store` | `type Store = frozendict[Realm, Impl[Any]]` | `σ : (r : R) ⇀ 𝒱_r` — `ctx[@@store]` (Table 2). **Keyed by realm alone**, per Definition 24 and line 1082's "two keys sharing a realm sharing one binding": a `(key, realm)`-keyed store would give two keys isolated to one realm two independent bindings, which is Definition 24's mechanism removed. §4.4's `K × R` pairing is a pair-keyed *declaration* set in the calculus, never a pair-keyed store. |
| `Realms` | `type Realms = frozendict[Key[Any, Any], Realm]` | `ρ : K ⇀ R` — `ctx[@@isolate]`. A key outside `dom(ρ)` resolves to **its own realm**, Definition 24. |
| `Intercepts` | `type Intercepts = frozendict[Key[Any, Any], Any]` | `ι : (k : K) → ℳ_k` — `ctx[@@intercept]`; absent means `ε_k` |
| `Impl` | `@dataclass(frozen=True, slots=True)` `class Impl[V]:` `key: Key[V, Any]`; `value: V`; `fiber: FiberLike`; `ctx: ContextLike` | **R-C.** Table 2's `Impl` (line 3018). One record per binding, installed into the store slot and handed, *by reference*, into every dependent's `fiber.committed` — so `impl.fiber.uid` is what `target_view` tuples (line 3272) and what `relied` reads, and `impl.fiber.ctx` is what Algorithm 7 Line 7 dereferences for `δ_k` (line 3448), with no registry round trip. `ctx` is the context the `set` was issued on, which may be a derived child of `fiber.ctx`; Algorithm 7 reads the tag off `fiber.ctx` as written. |
| `FiberState` | `class FiberState(StrEnum): INACTIVE; LOADING; ACTIVE; UNLOADING` | `θ` (Definition 49 eq. 43) — **exactly four**, per **R-G**. LOADING is `Reloading` (Table 2). A failed fiber is INACTIVE with an `outcome`; `FAILED` is `inspection`'s derived label. |
| `View` | `type View = frozendict[Key[Any, Any], Impl[Any]]` | `ω` — `fiber.committed`, holding the same `Impl` objects the store holds |
| `Target` | `type Target = frozendict[Key[Any, Any], Uid]` | the uid projection of `ω`; `fiber.target` is `Target \| NoTarget`. Stored as the map itself, not a hash of it (OD-3). |
| `Candidate` | `@dataclass(frozen=True, slots=True)` `class Candidate:` `uid: Uid`; `inject: frozendict[Key[Any, Any], Any]`; `realms: Realms`; `tags: frozendict[Key[Any, Any], object]` | the projection Algorithm 3 Line 5 and Algorithm 7 Line 17 need of one registry row. Declared here because three modules take it: `decisions.candidates` consumes it, `registry` builds it, `composition.affected` returns a predicate over it. **`tags` is the RESOLVED delimiter table, read through the context's parent chain, not the tags a context wrote itself** (settled at wave 2); `realms` likewise resolves through the parent chain, by §1.4's sharing rule rather than by eq. 64. The paper leaves `registry` no choice: eq. 64 holds *because* "a delimiter is written on a context and inherited by every context derived from it" (lines 3436–3437), and Algorithm 7 Line 6 writes the fresh tag on the **entry's** context alone, so `affected` is asking each candidate whether it inherits that write. Project only locally-written tags and every descendant dependent — which wrote no tag of its own — reads as not owning, `own` separates nobody, and §5.2.1's reassignment mechanism is silently absent rather than approximated. |
| `NotifyTest` | `type NotifyTest = Callable[[Candidate, Key[Any, Any]], bool]` | Algorithm 3 Line 5's **realm** test, which Algorithm 7 Line 18 substitutes `affected` for — the line's `key ∈ fiber.inject` conjunct is *not* a `NotifyTest`'s business but `decisions.candidates`' own (§1.7, settled at wave 2), which is what makes the two predicates interchangeable here. **It is a *required* argument of `decisions.candidates`, not a defaulted one**: Line 5 compares the candidate's realm for the key against the **notifying context's** realm (`fiber.ctx[@@isolate][key] = ctx[@@isolate][key]`), and nothing a `NotifyTest` receives names that context, so a default built inside `candidates` would have to drop the realm discipline lines 3292–3294 rely on. Algorithm 3's own test is therefore built by `Runtime.notify` as a closure over the notifying `ctx`'s `Realms` and passed in (§1.7, §2.3). |
| `Instantiation` | `@dataclass(frozen=True, slots=True)` `class Instantiation:` `inject: frozendict[Key[Any, Any], Any]`; `provide: frozenset[Key[Any, Any]]`; `name: str`; `apply_for: Callable[[ContextLike], Callback]` | Algorithm 4 Lines 7–9 as a value: Definition 48's interface plus the configuration already bound. `apply_for` takes the *derived* context and returns `e`, because Line 9 binds `fiber.apply` against `fiber.ctx`, which does not exist until Line 8. Passing this instead of `(component, config)` is what lets `context.py` construct no `Fiber`. |
| `FiberLike` | `class FiberLike(Protocol):` `uid: Uid`; `inject: frozendict[Key[Any, Any], Any]`; `provide: frozenset[Key[Any, Any]]`; `name: str`; `apply: Callback`; `state: FiberState`; `outcome: BaseException \| None`; `origin: Origin`; `retired: bool`; `committed: View \| None`; `target: Target \| NoTarget`; `inertia: asyncio.Task[None] \| None`; `dispose: Accumulator`; `enrolment: Dispose \| None`; `@property def ctx(self) -> ContextLike`; `@property def parent(self) -> ContextLike` | the readable and writable surface of Definition 49's tuple, all of which Table 2 already makes public. Mutable attributes, not read-only properties, because Algorithm 5 writes `state`, `target`, `committed`, `inertia` and `outcome` from `registry.py`. `dispose` is the one `Accumulator` cell per fiber, which is why `model` takes `effects` as a row. **`enrolment` was added by §11** and is the one member beyond Definition 49 that is not Algorithm 5's own bookkeeping: the dispose handle `Context.use` armed on the **parent's** accumulator for this row, i.e. the entry whose recovery is this row's O-Retire (Definition 52). `Context.use` writes it and `Runtime.remove` clears it, which is how O-Remove releases the row rather than only unregistering it (§9.9's measurement, §11.1's ruling); it is a field here because `use` holds the fiber only as a `FiberLike` and `remove` receives one, so this is the smallest surface the one writer and the one reader meet on. |
| `ContextLike` | `class ContextLike(Protocol):` `@property def fiber(self) -> FiberLike`; `@property def host(self) -> HostLike`; `def __getitem__[V](self, key: Key[V, Any], /) -> V`; `def effect(self, callback: Callback, /, *, label: str \| None = None) -> Dispose`; `def tag(self, key: Key[Any, Any], /) -> object`; `def realms(self, keys: AbstractSet[Key[Any, Any]], /) -> Realms`; `def derive_for(self, fiber: FiberLike, /) -> ContextLike` | what a `Fiber`, an `Impl` and the runtime need of a context. `tag` is `ctx[δ_k]` — the delimiter Algorithm 7 Lines 7 and 17 read — exposed as a **named method** rather than through `__getitem__`, so a coeffect key can never reach an opaque slot (§1.10, the internal slots). **`realms` is `ρ` resolved through the parent chain**, restricted to `keys` and *total* on them (a key the chain isolates nowhere maps to `key.own_realm`, Definition 24's diagonal, which is what `coeffects.realm_of` would default to). Added at the wave-4 integration, because it is the member `Candidate.realms` and `Claim.realms` are built from and the one `Runtime.notify` needs to construct Algorithm 3 Line 5's test (`decisions.realm_test` over the **notifying** context's table) — both reach a context only as a `ContextLike`, and `under-exposed-access` forbids either reaching `Context._realms`. Without it `registry.py` has no legal route to that table at all; `context._realms_of` had narrowed to `Context` and answered `frozendict()` for every foreign `ContextLike`, which reads as "isolates nothing" and silently makes a double's isolation invisible to `plan_insert`. `derive_for` is Algorithm 4 Line 8's `ctx[fiber ↦ fiber]`. |
| `HostLike` | `class HostLike(Protocol):` `def fresh_uid(self) -> Uid`; `@property def store(self) -> Store`; `def commit(self, store: Store, /) -> None`; `def rows(self) -> Iterable[FiberLike]`; `def instantiate(self, on: ContextLike, spec: Instantiation, /) -> FiberLike`; `def insert(self, fiber: FiberLike, /) -> None`; `def remove(self, fiber: FiberLike, /) -> None`; `def notify(self, ctx: ContextLike, keys: AbstractSet[Key[Any, Any]], test: NotifyTest \| None = None, /) -> frozenset[FiberLike]`; `def refresh(self, fiber: FiberLike, /) -> None`; `def divert(self, fiber: FiberLike, target: Target \| NoTarget, /) -> None`; `def spawn[T](self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False, eager: bool = False) -> asyncio.Task[T]`; `def spawn_transition(self, coro: Coroutine[Any, Any, None], /) -> asyncio.Task[None]` | the runtime as its own shell halves see it. `Context.use` calls `instantiate` rather than constructing a `Fiber`, which removes the last concrete edge between `context.py` and `fiber.py`. **`instantiate` is Algorithm 4 Lines 7–9 and registers nothing; `insert` is O-Insert's conclusion** (added at the wave-4 integration). Line 7 *builds* a `Fiber`; putting it in `F_γ` is the conclusion of the O-Insert that Definition 52 says the primitive takes, so registration was never part of Lines 7–9 — which is how §1.10c already described `instantiate`. Splitting them is what lets §2.4's stated preference, "re-check *then* insert", actually be written: with registration inside `instantiate`, `use` had to insert eagerly and re-check afterwards against a registry already holding its own row, which needed a self-filter and left a `use` whose callback never runs — a disarmed parent effect, a refused re-check — holding an **INACTIVE, un-retired, never-refreshed** row whose provision claim stood against `plan_insert`/`relied`/`quiet` for ever and which `remove` could never drop, O-Remove's `τ_n = ⊤` premise being unable ever to come to hold for it. Nothing reachable from `context.py` could retire such a row, so the split is the only close. **`remove` is O-Remove** — the one member that drops a row and clears its uid (§1.10c); without it a retired INACTIVE fiber keeps its provision claim forever, which Lemma 62(2) excepts explicitly, and `Loader.revise`, HMR's entry swap and `patch_isolation`'s reference path would all raise `ProvisionConflict`. `divert` is the **one** shared realization of Algorithm 5 Lines 4–11's inertia check, which both `refresh` and Algorithm 4's retire closure go through (§2.4). `spawn` is the one task factory and is **generic in the coroutine's result**, because `engine.arm` spawns `execute`, whose result is not `None`; `spawn_transition` is the same factory *plus* the quiescence accounting, and is the only entry point `divert` uses (§1.10c). |

**The store rule `commit` carries.** `commit(store)` is a whole-store swap, so **every mutation of the
store is a single await-free read-modify-write on the live `host.store`, and no caller may hold a
store value across an await.** `Store` is an immutable `frozendict`, so a read-await-commit would
silently drop any binding a concurrent provider installed in the window — and the sequence reads
perfectly well, which is why the rule is stated here rather than left implicit. §2.2's `set` callback
and §2.7's splice are then *instances* of a stated rule rather than two independent local decisions,
and §2.5's Lines 13–14 block is the same rule on the read side. The one place a store value is
deliberately carried past an await is `fiber.committed`, which is a *view* and not the store (§2.6).

### 1.3 `cordis.effects` — the pure effect algebra (§3.1)

| Name | Signature | Paper construct |
|---|---|---|
| `Inverse` | `type Inverse = Callable[[], None \| Awaitable[None]]` | `g : Γ → Γ` of Definitions 8/17 under R-B: the state is the live context, so an inverse takes and returns nothing. Sync *or* async; see §2.1 on the deviation from Algorithm 1 Line 16. |
| `Composite` | `type Composite = Callable[[], Coroutine[Any, Any, None]]` | the accumulator `φ` / `recover` / `fiber.dispose` (Table 2, line 3016). Always awaitable, because Algorithm 5 Line 26 is `await fiber.dispose()`. |
| `EMPTY` | `EMPTY: Chain = ()` | `idΓ` as a value — Algorithm 1 Line 3's initial accumulator and Line 27's reset |
| `IDENTITY` | `async def IDENTITY() -> None` | `idΓ` as a `Composite`, for the degenerate cases that need a callable |
| `Effect` | `type Effect = Inverse \| None \| Awaitable[Inverse \| None] \| Iterator[Inverse \| None] \| AsyncIterator[Inverse \| None]` | `𝔈Γ` and `ℑΓ` through one type — the ad-hoc polymorphism of line 3053. `Iterator`/`AsyncIterator` is `ℑΓ`; the other three are `𝔈Γ` through Definition 19's degenerate embedding (eq. 19, line 781). |
| `Callback` | `type Callback = Callable[[], Effect]` | the `callback` of `ctx.effect(callback)` (Table 2) |
| `Shape` | `Shape = Literal["aiterator", "iterator", "coroutine", "value"]` | — **four members, one per branch of `read_callback`**, because `Effect` admits a sync `Iterator` as well as an `AsyncIterator` and a plain generator has no `__anext__`. §2.1's `execute` and U2's brief say *four* as well; a three-member `Shape` driven with `await anext(obj)` alone raises `TypeError` on every sync generator a component writes. |
| `read_callback` | `def read_callback(result: Effect, /) -> tuple[Shape, Any]` | **the dispatch of line 3053**, as a pure classification of what `callback()` returned: has `__anext__` → `"aiterator"`; has `__next__` → `"iterator"`; awaitable → `"coroutine"`; otherwise a plain inverse already in hand (eq. 19), `"value"`. |
| `advance` | `async def advance(shape: Shape, obj: Any, /) -> tuple[bool, Inverse \| None]` | one step of either iterator shape, returning `(done, value)`: `await anext(obj)` under `StopAsyncIteration` for `"aiterator"`, `next(obj)` under `StopIteration` for `"iterator"`. It exists so `execute` has **one** loop over both shapes rather than two (§2.1); it is the only impure name the pair adds. |
| `Chain` | `type Chain = tuple[Inverse, ...]` | Definition 18's accumulator `φ`, **as a value, newest first**. Not a closure chain: see the note below. |
| `fold` | `def fold(acc: Chain, new: Inverse \| None, /) -> Chain` | Definition 18's `φ ∘ g`, **R-A**: a tuple *prepend*, so position 0 is the newest and runs first. `new is None` returns `acc` unchanged (Algorithm 1 Line 6's `if value then`). |
| `without` | `def without(chain: Chain, inverse: Inverse, /) -> Chain` | **added by §11**: `φ` minus one entry, **by `is` and never `==`** — a component-supplied inverse may carry an `__eq__` of its own, and dropping the wrong entry loses an undo, which OD-6 forbids. Total (a chain the entry is not in comes back unchanged, the same object), pure, and every occurrence goes. It is the decision half of `Accumulator.discard`, and it states no premise of its own: dropping an entry is sound only where that entry has become `idΓ`, which is the caller's premise — a completed `arm` recovery, or O-Remove's already-retired child (§11.1). |
| `unwind` | `async def unwind(chain: Chain, /) -> None` | `lifo` for a teardown: a `CancelledError` the task was not asked for becomes a `RecoveryFailed` of a `StrayCancellation` and every failure beside it (§11.22). `unload`, `arm`'s recovery and `shutdown`'s root unwind call it. |
| `lifo` | `async def lifo(chain: Chain, /) -> None` | applies `φ ∘ g₁ ∘ ⋯ ∘ g_k` (line 770) as an **iterative loop over the tuple**, `g_k` first. **`lifo` is the one place an inverse is performed and the one place an inverse's returned awaitable is awaited** — `fold` stays a pure, synchronous prepend over values, which is what lets Definition 18's associativity and Theorem 16's exactness be property-tested on it directly. It continues past a raising inverse and groups the failures as a `RecoveryFailed`, except for a `CancelledError`, which it never collects (§2.9). |
| `composite` | `def composite(chain: Chain, /) -> Composite` | `partial(lifo, chain)` — a `Chain` presented as the single awaitable `fiber.dispose` that Algorithm 5 Line 26 awaits. |
| `Accumulator` | `class Accumulator:` `__slots__ = ("chain", "epoch")`; `chain: Chain`; `epoch: int`; `def push(self, inverse: Inverse \| None, /, *, epoch: int \| None = None) -> None`; `def extend(self, chain: Chain, /) -> None`; `def discard(self, inverse: Inverse, /) -> None`; `async def run(self) -> None`; `def reset(self) -> None` | `ctx.dispose` / `fiber.dispose` as a mutable cell over a tuple (Table 2, line 3016). `push` is `fold` — a prepend, R-A; `extend` prepends a whole `Chain`; `run` is `await lifo(self.chain)`, an **iterative loop**, so teardown cost is linear and the recursion limit is never reached; `reset` is Algorithm 5 Line 27 (`chain = EMPTY`) **and bumps `epoch`**; **`discard` was added by §11** and is `effects.without` applied to the cell — the one shrinking operation, by identity, idempotent, carrying no epoch and needing none (§11.1 says why, and why a stale discard must be inert rather than refused). It is the **sink `engine.execute` writes into as each inverse is produced** rather than a value `execute` returns, which is what makes cancellation safe (§2.1). `epoch` is what separates one episode from the next: `fiber.ctx` is built once at instantiation and reused across episodes, so a `DeadContext` guard keyed on the fiber's *state* alone cannot tell a leftover background task of a closed episode from a live one. A push whose `epoch` no longer matches is refused with `DeadContext`, so a closed episode cannot install onto the next one's accumulator and the new episode never withdraws something it did not install — Corollary 69's per-episode exactness in both directions (OD-7). **Which caller supplies that epoch was wrong here until the wave-3 integration, and the correction matters to U11:** this row said "`arm` captures the epoch at the moment the effect is armed and passes it back on every push", which is inert by construction. `arm`'s one push is Line 17's, synchronous, with nothing between the read and the push that could bump the cell, so the comparison can never refuse; and `arm`'s §1.9 signature has no epoch channel to give it a better one. Worse, adding one would put the refusal **after** `spawn`, leaving an armed effect running with its inverses in a `mine` nobody can reach, which is the single thing OD-6 forbids. The epoch's one real realization is **`execute`'s `epoch=` keyword**, which `reload` passes as `fiber.dispose.epoch` (§2.5 Line 15): an `apply` iteration that resumes after its own episode was torn down is refused at its next push, which is the case the epoch exists for. For `ctx.effect` the per-episode distinction has no channel in this design and `Context.effect`'s refusal is OD-7's state test, raised before `arm` (§1.10a). It lives **here and not in `engine`** so that `model.FiberLike` can type `dispose: Accumulator` without `model` importing a shell module. **It is compared by identity, never structurally** (wave 1 ships `@dataclass(slots=True, eq=False)`, equivalent to the hand-written `__slots__` above and keeping §3.2's budget exactly as given): a generated `__eq__` over `(chain, epoch)` would make two *different* cells holding one chain compare equal and set `__hash__ = None`, while §1.10a's claim that "`fiber.dispose` is provably the same slot `ctx.effect` writes and Algorithm 5 Line 26 applies" is a claim about identity. |
| `compose_effects` | `def compose_effects(f: Callback, g: Callback, /) -> Callback` | `f ⋄ g` (Definition 9): performs `g` first, folds its inverse, then `f`; the composite inverse is `s ∘ t` with `s` (the earlier) applied **after** `t`. Exported because the monoid law (Theorem 10) is a tested property, not because the runtime needs it — `execute`'s fold *is* repeated `⋄`. |

**Why the accumulator is a tuple and not a composed closure.** Writing `fold` as `async def _(): await new(); await acc()` makes the accumulator a closure nested once per tracked effect, so applying it recurses once per inverse. Measured on CPython 3.15 at the default recursion limit of 1000: 900 nested inverses apply, **2000 raise `RecursionError` before the first inverse runs**. A long-lived plugin fiber past ~900 tracked effects could then never be torn down at all — the failure is total, not degraded. The tuple makes `lifo` a loop and the bound irrelevant, and `fold` stays a pure total function over values, so Definition 18's associativity and Theorem 16's exactness are still property-tested directly on it.

**Recovery is LIFO-*sequential*, never concurrent.** Line 3296 — "`fiber.dispose` initiates a fiber's effects concurrently and a wait placed within one of them would leave the rest unordered" — is the one sentence in the paper that suggests parallel inverse application, and it cannot be reconciled with Definition 18, Theorem 16 (each inverse meets the state its own application produced) or the three prose LIFO statements (lines 770, 1849, 3222). Concurrency is licensed only by Theorem 43, whose independence hypothesis is **supplied and never checked** (Definition 46, line 1461), so the semantics every proved theorem is stated at is sequential LIFO. That is what `lifo` implements; a `gather`-based unwind is X-10, off by default. The regression test deliberately mixes sync and awaitable inverses against a shared ledger so a `gather`-based implementation fails it rather than passing by luck. Line 3296's real content is kept where it belongs: Algorithm 5 Line 25's drain sits **ahead of** the whole recovery rather than inside one inverse (§2.5).

### 1.4 `cordis.coeffects` — the pure coeffect algebra (§3.2, Algorithm 2's decisions)

The tables themselves (`Store`, `Realms`, `Intercepts`, `Impl`) are declared in `model` (§1.2b);
this module is the pure *functions* over them. Its row is `["errors", "keys", "model"]`: it names
no inverse and builds none — a binding plan is values, not effects.

**The one sharing rule, named here because five separate constructions depend on it.** The value
store is **shared by reference across a whole context lineage**; the realm, interception and
delimiter tables are **per-`Context` overlays resolved through the parent chain** — a child holds
only the entries it itself set and defers everything else to its parent, walking up until a
`Context` has the key or the root is reached.

That is **not** the copy-on-derive rule a first reading suggests, and the difference is
load-bearing. Copy-on-derive gives the same answers for a *static* tree, but Algorithm 7's whole
mechanism is that "a delimiter is written on a context and **inherited by its descendants**"
(lines 3436–3437) — eq. 64 (`γ'[δ_k] = d₁ ⟺ γ' is derived from the entry's context`) holds only
if Line 6's fresh tag and Line 8's `ρ'`, both written on a context that already has descendants,
are visible *through* those descendants. With copied frozendicts they are not: `affected`
misclassifies every context derived before the reassignment, and a nested entry's realm never
actually moves. §5.2.1's `intercept` branch — "updated in place … needs no reload" (line 3415) —
is the same mechanism and is unrealizable without it. Overlay-plus-parent-pointer keeps every
property copy-on-derive was invoked for: a child still **overrides only what it sets**, so
Definition 23's derived realization is still inverse-free (lines 926–937: discarding the child
suffices, because the child owns only its own overlay), Definition 24's two-layer resolution still
works across a `ctx.use` (the child resolves its own `ρ` against the *shared* `σ`), Definition 27's
merge still does not reach the parent, and Algorithm 7's splice is still coherent (one store to
splice, however many contexts derive from the entry's).

It is asserted in the suite through public behaviour only: a `set` on a derived context is visible
through the parent at the same realm (which a copy-on-derive **store** would fail); deriving via
`isolate`/`intercept` leaves the parent's own resolution unchanged at every key (which a *shared*
realm table would fail); and a tag or realm written on an ancestor **after** a child was derived is
visible from that child (which copy-on-derive tables would fail). The third is the one the old
wording got wrong, and it is what Algorithm 7 rests on.

| Name | Signature | Paper construct |
|---|---|---|
| `apply_operation` | `def apply_operation[V, X, B](op: Operation[V, X, B], arg: X, store: Store, realm: Realm, /) -> tuple[Store, Callable[[Store], Store], B]` | the lift `a_Σ(x)(σ)` of eq. 31, defined when the realm is bound. Typing an operation of `k` on `𝒱_k` "is what confines it to the binding at `k`: the lift reads and writes that binding and leaves every other key as it stands" (lines 1079–1080) — the confinement Definition 55, Lemma 57 and Theorems 43/47/68 all consume. **The port ships the lift and does not add a `Context` method that invokes it**: Table 2 has no such member and the public API is the paper's. Confinement is therefore a standing *author obligation*, recorded in the README's "What is not here" beside the unchecked inverse witness (lines 3055–3061) and the unchecked commutativity witness (Definition 46); exposing it is X-9. |
| `realm_of` | `def realm_of(realms: Realms, key: Key[Any, Any], /) -> Realm` | `ρ(k)`, with the `k ∉ dom(ρ) ⇒ ρ(k) = k` default (Definition 24). A **pure read**: `realms.get(key) or key.own_realm`. The diagonal is one stable object per key because `Key.own_realm` is a field created at construction (§1.2), not a cache written into a frozen dataclass on first use. **Read §1.2's `Key` row before writing this**: the field makes the diagonal one stable object per *object*, not per key name, so `ρ` is not a function of the key and a composition must share one `Key` object per name. The alternative the paper's `R ⊇ K` licenses — `realms.get(key) or key`, the key used as its own realm — is recorded there with what it costs, and U3 owns the choice. |
| `read` | `def read(store: Store, realms: Realms, key: Key[V, Any], /) -> Impl[V] \| None` | `get(k)` of Definition 25 as the **never-failing** lookup (line 3329–3330). Algorithm 2 Lines 1–3. |
| `plan_set` | `def plan_set(store: Store, realms: Realms, key: Key[V, Any], provide: AbstractSet[Key[Any, Any]], /) -> Realm \| AlreadyProvided \| UndeclaredProvision` | Definition 25's `set` precondition **and** Definition 48's `dom(σ_n) ⊆ p_n`, as one pure decision returning the resolved realm or the error that refuses it. Algorithm 2 Lines 5–7. The shell calls it **synchronously inside `ctx.set`, before any effect is registered** (§2.2), so Definition 19's "a violated precondition is signalled as an error producing no transition" actually reaches the caller. |
| `plan_unset` | `def plan_unset(store: Store, realm: Realm, provider: Uid, /) -> Store` | `σ ∖ ρ(k)`, Algorithm 2 Line 10, at the realm it is given. A no-op if the slot now holds another provider's `Impl`. **The realm it is given is `installed_at`'s answer, not the captured local** (§11): OD-4(a) is still the ruling, and `installed_at` refines it to follow an install Algorithm 7 Lines 13-14 moved, which is what keeps Corollary 69 true for a spliced binding. |
| `installed_at` | `def installed_at(store: Store, installed: Impl[Any], /) -> Realm \| None` | the slot one install occupies now, by the `Impl`'s `install` token (§12.4), which a lifted operation's copy keeps, or `None` for one the store no longer holds. OD-4(a) read at the install rather than at a realm symbol (§11); **not** a `(provider, key)` search, which cannot tell apart two installs of one key by one fiber at two realms. |
| `derive_realm` | `def derive_realm(realms: Realms, key: Key[Any, Any], realm: Realm, /) -> Realms` | `isolate(k, r) = (ρ[k ↦ r], σ)`, Definition 25. **No precondition** — "a key already isolated is reassigned rather than refused" (line 972). |
| `derive_metadata` | `def derive_metadata(intercepts: Intercepts, key: Key[Any, M], metadata: M, /) -> Intercepts` | `intercept(k, ν) = (ι[k ↦ ι(k) ⊕_k ν], σ)`, Definition 27 — a **merge**, right-biased: `ν` takes priority (line 3175–3176) |
| `effective_metadata` | `def effective_metadata(intercepts: Intercepts, declared: Any \| None, key: Key[Any, M], /) -> M` | `d(k) ⊕_k ι(k)` of Definition 27, defaulting the absent side to `ε_k` |
| `satisfies` | `def satisfies(provided: AbstractSet[Pair], inject: AbstractSet[Pair], /) -> bool` | `σ ⊧ d` (eq. 22) |
| `Notify` | `Notify = Literal["activating", "deactivating", "neutral"]` | Definition 22's three outcomes |
| `classify` | `def classify(before: AbstractSet[Pair], after: AbstractSet[Pair], inject: AbstractSet[Pair], /) -> Notify` | `notify_d(σ, σ')` (Definition 22). Shipped and tested as the *classification law* Algorithm 3's dispatch filter answers to; the runtime itself relies on `refresh`'s idempotence instead (line 3142). |

### 1.5 `cordis.component` — Definition 48

| Name | Signature | Paper construct |
|---|---|---|
| `Component` | `@dataclass(frozen=True, slots=True)` `class Component[C]:` `apply: Callable[..., Effect]`; `inject: frozendict[Key[Any, Any], Any]`; `provide: frozenset[Key[Any, Any]]`; `name: str`; `update: Update[C] \| None = None` | `(d, p, e) ∈ ℭΓ`, plus the optional §5.2.1 `config` hook (below). `apply` is typed loosely (`Callable[..., Effect]`) rather than naming `Context`, which is the existing repository dodge for the `TYPE_CHECKING`-counts-as-an-edge rule (`libs/cordis/CLAUDE.md`, on `Step`). Its real signature is `(ctx: Context, config: C) -> Effect`, Algorithm 4 Line 9. |
| | `inject` | `d : 𝔇Γ` (Table 2 `fiber.inject`). A **mapping**, not a set: the value is the component's declared metadata `d(k)` of Definition 26's `𝔇_inter`, `None` where the component declares none. `key in component.inject` is Algorithm 3 Line 5's and Algorithm 6 Line 5's test either way, so Definition 21's `𝔇_Σ = Set(K)` is the degenerate case. |
| | `provide` | `p : 𝔓Γ` (Table 2, "the component's `provide`"). Definition 48: "no key outside `p` is one its effect function installs a binding at" — structurally enforced by `Context.set` (§2.4). |
| `bind_config` | `def bind_config(component: Component[C], config: C, /) -> Callable[[Any], Callback]` | Algorithm 4 Line 9. Folds `config` into a fixed `e` **at `ctx.use` time**, so `fiber.apply` never re-reads it and Lemma 59(5) ("`d_n, p_n, e_n, π_n` … never written again") holds literally. §4.4 Configuration, line 2944: "one such component bound to two payloads is two components of Definition 48". |
| `bind_cell` | `def bind_cell(component: Component[C], cell: ConfigCell[C], /) -> Callable[[Any], Callback]` | the **delivery path for §5.2.1's `config` change** (lines 3417–3418: "handed to the component, which decides how to apply the new payload … reloading only on a material change"). A `Component[C]` declaring an `update` hook is bound against a one-slot cell the **loader** owns rather than against a frozen payload, so a `config` revision can write the new payload and call the hook without a reload. §4.4 Configuration line 2944 ("two payloads is two components") makes this a **named deviation**, recorded exactly as Algorithm 7's is: a cell-bound component's `e_n` reads a value that changed after its entry, which a per-step Lemma 59(5) check over that path is specified to fail. The exemption is paid for the same way — the hook's only sanctioned *outcomes* are "no material change" (nothing happens) and "material change" (the loader falls back to `revise`, which is the calculus's answer), so the endpoint is the same either way, and `test_config_update_endpoint_equals_revision` is what justifies it. A component declaring no `update` hook is bound with `bind_config` and every `config` change is a `revise`, which is the paper's reading with no deviation at all. **Its one caller is `Context.use(component, cell=cell)`** (§1.10a, settled at the wave-6 integration): `use` is what builds the `Instantiation`, so a cell prepared by the loader reaches `apply_for` through that keyword and nowhere else. Without it this member has no caller at all, which is what shipped at wave 6 — the loader bound its cell through a `dataclasses.replace` wrapper of its own and this row described a path nothing took. |
| `ConfigCell` | `class ConfigCell[C]:` `__slots__ = ("payload",)`; `payload: C` | the one-slot cell above. Declared in `component.py` because `bind_cell` needs it and `loader.py` writes it; it is the only mutable thing `component.py` defines, and `ConfigCell` is not a paper construct. |
| `Update` | `type Update[C] = Callable[[Any, C, C], bool]` | a component-declared `update(ctx, old, new) -> bool` hook: `True` means "I applied it, do not reload", `False` means "material change, reload me". `@component(update=...)` declares it (§1.6). Nothing in the paper names it; it is what makes line 3418's "decides how to apply the new payload" expressible at all, and a component that declares none is the default. |

### 1.6 `cordis.authoring` — the Python authoring surface

| Name | Signature | Paper construct |
|---|---|---|
| `component` | `def component[C](*, inject: Iterable[Key[Any, Any]] \| Mapping[Key[Any, Any], Any] = (), provide: Iterable[Key[Any, Any]] = (), name: str \| None = None, update: Update[C] \| None = None) -> Callable[[Callable[[Context, C], Effect]], Component[C]]` | builds a `Component` (Definition 48) from a plain function or async generator; `update` is §1.5's optional `config` hook. Two `@overload`s: without `update`, the factory returns a decorator that is itself generic in `C` (the `def` line above would have `C` solved to `Never` at the factory call, where nothing mentions it, and `use` would then accept no configuration but `None`). An async generator function *is* an `ℑΓ` (line 777: "the structure mainstream languages expose through the `yield` operator … so the model maps directly onto the generators they already provide"). |
| `Deps` | `class Deps:` `def __init__(self, ctx: ContextLike, /) -> None`; subclassed per component, its class attributes being `Dependency` descriptors; `def __init_subclass__(cls)` collects them into `cls.keys: frozenset[Key[Any, Any]]` | §6.4's requirement, line 3819–3820: "a way to interpose on access transparently … e.g., via JavaScript's `Proxy` object or **Python's descriptor protocol (`__get__`)**". See OD-1. `cls.keys` is what `@component(inject=SomeDeps.keys)` reads, so the declaration is written once. **Spelled `.keys`, not the class** (settled at wave 2): `component`'s signature in this same section takes `Iterable[Key] | Mapping[Key, Any]`, the signature is what "every public name and signature matches §1" is checked against, and `frozenset[Key]` already satisfies it — so no widening to `type[Deps]` is owed and mypy rejects the class form on its own. An earlier draft of this row wrote `inject=SomeDeps`, which the signature beside it never admitted. |
| `Dependency` | `class Dependency[V]:` `def __init__(self, key: Key[V, Any], /) -> None`; `def __get__(self, obj: Deps \| None, owner: type \| None = None, /) -> V` | one declared dependency. **Which chain it walks is fixed and is not a per-call choice:** `__get__` reads the `ContextLike` the `Deps` instance was constructed with and delegates to `ctx[self.key]`, so the walk starts at *that* context's fiber and runs Algorithm 6 exactly as `ctx[key]` does — there is no frame inspection, no `sys._getframe`, and a `Deps` built on one context never resolves against another. An author holding a `Deps` built on a context whose fiber has since unloaded gets `InactiveAccess`, the same as `ctx[key]`. `obj is None` (access on the class) returns the descriptor itself for introspection. `__get__` gives per-key static types (mypy sees `V`), which a `__getattr__` catch-all — what §6.4 calls the inferior "runtime reflection" fallback — cannot, and which a `Protocol`-typed context cannot either. |

**A workspace constraint the owner must rule on before this surface is useful.** The root gate's
`cordis-in-wiring-only` rule (`pypeeker_rules/apps.py:185-201`) flags *any* module that imports
`cordis` or `cordis.*` unless it is a plugin's `wiring.py` or a listed app shell module: "keep the
value a plain library and bind it from the wiring". A `Deps` subclass has to be written beside the
value it feeds — in the plugin's value module — so as things stand the typed surface §6.4 asks for
cannot legally exist in this workspace outside `wiring.py`. That is a cross-package decision, not a
`libs/cordis` one; it is recorded as **OD-16** and the surface ships regardless, because the port's
job is the paper's API.

The present package's `venusian`-backed `scan` is **dropped**: Algorithm 10 Line 6 imports a module
by url and reads its exported component, so attach-and-scan has no job left. `venusian` leaves
`pyproject.toml` and its mypy override goes with it.

### 1.7 `cordis.decisions` — the per-step pure decisions (Definitions 49/53/54, Algorithms 3/5/6)

`decisions` never touches a task, the store object, a module or a file. Every function takes
values and returns a decision.

| Name | Signature | Paper construct |
|---|---|---|
| `digest` | `def digest(view: View, /) -> Target` | the uid projection of `ω` — `{k: impl.fiber.uid}`. `target == fiber.target` is then the single comparison line 3273 asks for, and the **uid**-only projection is what makes lines 3273–3275 and 3277–3279 true together (R-C). |
| `target_view` | `def target_view(*, retired: bool, inject: AbstractSet[Key[Any, Any]], realms: Realms, store: Store, active: AbstractSet[Uid]) -> Target \| NoTarget` | **Definition 53 / eq. 48.** `NoTarget` when `τ_n`, or when some declared key has no **ACTIVE** provider (`σ_γ` is the union over ACTIVE fibers alone, eq. 46 — which is why `active` is a parameter and not read off the store). **It takes no `failed` flag:** Algorithm 5 Line 4's write is unconditional once Line 3's guard passes, and §4.4's "`quiet` admits a failed fiber whatever its target view" (line 2911) only has content if a failed fiber's target is still recomputed. Withholding re-entry is Line 5's business, not Line 2's (see `decide_refresh`). |
| `resolve` | `def resolve(*, inject: frozendict[Key[Any, Any], Any], realms: Realms, store: Store, active: AbstractSet[Uid]) -> View \| None` | Algorithm 5's `resolve(inject)` helper (line 3215: "returns the bindings the declared keys currently resolve to"). Returns the **same `Impl` objects** the store holds, by reference (R-C). `None` when some key is unresolved. **Synchronous**, which is what lets Algorithm 5 Lines 13–14 sit in one block with no await (§2.5). |
| `quiet` | `def quiet(rows: Iterable[Quiescence], /) -> bool` | eq. 49, with §4.4's amendment: "`quiet` admits a failed fiber whatever its target view" (line 2911) — the extra clause keys on `Quiescence.has_outcome`, i.e. `outcome is not None` for **any** origin, **not** on a state tag (R-G) and **not** on `decide_refresh`'s narrower `failed`. **It relaxes eq. 49's `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` line and that line alone** (settled at wave 3; §4.4 says it of a fiber that "arrives at `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` having installed nothing", line 2908, and that is the line a failed fiber violates — `decide_refresh` answers `"record"` for it for ever while `target_view` keeps recomputing a non-⊥ target). A fiber mid-LOADING or mid-UNLOADING is **not** quiet whatever it carries, because §1.10c requires `quiet` and `settle()`'s transition count to agree by construction and a transition in flight is counted. Pinned in all three directions, the reachable ACTIVE-with-an-outcome case included. |
| `Quiescence` | `@dataclass(frozen=True, slots=True)` `class Quiescence:` `uid: Uid`; `state: FiberState`; `has_outcome: bool`; `target: Target \| NoTarget`; `committed: Target \| NoTarget` | the projection `quiet` needs of one fiber. The field is **`has_outcome`, deliberately not `failed`**: it is `outcome is not None` — **any** outcome, an iteration raise and a recovery failure alike — because §4.4's clause is that a settled fiber carrying an error is quiet, and a recovery-failed fiber at a settled state is every bit as quiet as an iteration-failed one. `decide_refresh`'s `failed` parameter is a **different** predicate (`origin == "iteration"`), and two fields both spelled `failed` with two meanings is exactly the conflation this name avoids. |
| `relied` | `def relied(uid: Uid, rows: Iterable[Reliance], /) -> bool` | **Definition 54 / eq. 50.** Reads *installed* fibers' **committed** views (not their live targets), `m ≠ n`. Per-binding, not per-fiber (line 1899). It applies the printed `∃k ∈ d_m. ω_m(k) = n` **literally** — quantifying over `Reliance.inject` and reading through `Reliance.committed`, not iterating the whole view (settled at wave 3; the two coincide in any state satisfying Definition 63 clause 3, and this function *is* `calculus.applicable("L-Unload")`'s premise, so fidelity to the equation is the point). See the `Reliance` row for the demand that makes on whoever projects a row. |
| `relied_coarse` | `def relied_coarse(uid: Uid, provide: frozenset[Key[Any, Any]], realms: Realms, rows: Iterable[Reliance], /) -> bool` | line 1902's **coarser** test, `∃m ≠ n, k ∈ d_m. installed_m(γ) ∧ k ∈ p_n`. It needs three things `relied` does not: the candidate's **own provision `p_n`** and its **realms** (the coincidence is read at `(k, r)` pairs, §4.4 Isolation), and each row's **declared keys `d_m`** — which is why `Reliance` carries `inject`. Without them the function cannot be written, and the advertised "assert the equality over random registries" — the thing that turns the paper's stated coincidence into a checked one — cannot be written either. Lines 1902–1903 state that the two readings coincide under O-Insert's single-source discipline; both compute from one row projection so the assertion is mechanical. |
| `provided` | `def provided(store: Store, uid: Uid, /) -> frozenset[Key[Any, Any]]` | Algorithm 5's `provided(fiber)` helper (line 3216: "returns the keys whose binding this fiber installed"). The **dynamic** `dom(σ_n)`, not the static `p_n` — see OD-15. Used at Lines 19 and 25. |
| `plan_insert` | `def plan_insert(provide: frozenset[Key[Any, Any]], realms: Realms, rows: Iterable[Claim], /) -> None \| ProvisionConflict` | **O-Insert's last premise** (`∀m. p ∩ p_m = ∅`) read at `(k, r)` pairs (§4.4 line 2927), as a pure decision the shell consults before registering a fiber. This is what `Context.use` calls; `calculus.applicable("O-Insert")` calls the same function, which is why the oracle and the shell cannot disagree about the premise. |
| `Claim` | `@dataclass(frozen=True, slots=True)` `class Claim:` `uid: Uid`; `provide: frozenset[Key[Any, Any]]`; `realms: Realms` | the projection `plan_insert` needs of one registry row. Quantifies over `dom(F_γ)` **unconditionally on lifecycle state** (line 1747). |
| `Reliance` | `@dataclass(frozen=True, slots=True)` `class Reliance:` `uid: Uid`; `installed: bool`; `committed: View \| None`; `inject: frozenset[Key[Any, Any]]`; `realms: Realms` | the projection both readings of Definition 54 need of one row. `committed` is what `relied` reads (eq. 50, per-binding); `inject` and `realms` are what line 1902's coarser reading reads (per-fiber, at pairs). One projection, two functions, so the asserted equality compares two computations over the same data. **The projection is a demand on whoever builds it, settled at the wave-3 integration:** `relied` applies eq. 50's `∃k ∈ d_m. ω_m(k) = n` literally, quantifying over `inject` and reading through `committed`, so `registry`, `inspection` and `calculus` must each project `inject` as the fiber's **whole** `d_m` and `committed` off the **same** fiber at the **same** moment. A filtered or empty `inject` beside a full view makes the row read as relying on nobody, which silently empties L-Unload's guard — the unsafe direction, not the conservative one. (Iterating `committed.values()` instead fails safe but deviates from the printed equation; the two agree in any state satisfying Definition 63 clause 3, and fidelity wins here because this function *is* `calculus.applicable("L-Unload")`'s premise.) |
| `candidates` | `def candidates(keys: AbstractSet[Key[Any, Any]], rows: Iterable[Candidate], test: NotifyTest) -> frozenset[Uid]` | **Algorithm 3 Lines 2–9** as a pure filter. **`candidates` applies `key in candidate.inject` itself, and `test` is only the second conjunct** (corrected at wave 2 — an earlier draft of this row and of `composition.affected` left the membership test to `test`, so Algorithm 7's substitution dropped it). Line 5 is a **conjunction**, `key ∈ fiber.inject` **and** `fiber.ctx[@@isolate][key] = ctx[@@isolate][key]`, and Algorithm 7 Line 18's own comment is "in place of **the realm test** of Algorithm 3" — the *second* conjunct only. So the declaration test belongs in `notify`'s own loop, which is `candidates`, where it holds for both call sites; nothing a caller passes can drop it. **`test` is still required and has no default:** a `NotifyTest` is handed only a `Candidate` and a `Key`, so a default built here could not see the notifying context's realms, and the realm discipline lines 3292–3294 rely on would go silently missing (Line 25's drain would wait on dependents resolving the key in another realm). `Runtime.notify` builds Algorithm 3's realm test as a closure over the notifying `ctx`'s `Realms` and passes it in (§2.3); Algorithm 7 Line 18 passes `composition.affected` at the same parameter. The inner `break` (Line 8) is realized by `candidates` returning a *set* of uids: one refresh per fiber per notification however many keys match. |
| `realm_test` | `def realm_test(origin: Realms, /) -> NotifyTest` | **Algorithm 3 Line 5's realm half**, as the closure `Runtime.notify` passes: `lambda cand, key: realm_of(cand.realms, key) == realm_of(origin, key)`. The `key in cand.inject` conjunct is **not** here: it is `candidates`' own (above), so this function and `composition.affected` are interchangeable at that parameter, which is what Line 18 requires. Pure, and the one place the paper's own default lives, so a reader looking for Line 5's realm test finds it under its own name rather than inside a shell method. |
| (`Candidate`) | declared in `model` (§1.2b) | `notify` projects the **whole** registry, unfiltered by state: line 3142's appeal to "`refresh`'s idempotence renders a neutral change harmless" is only needed if `notify` can hand `refresh` fibers that need no change. |
| `Refresh` | `type Refresh = Literal["none", "record", "load", "unload"]` | — |
| `decide_refresh` | `def decide_refresh(*, target: Target \| NoTarget, recorded: Target \| NoTarget, in_flight: bool, failed: bool) -> Refresh` | **Algorithm 5 Lines 2–11.** **`failed` is `origin == "iteration"`, not `outcome is not None`:** line 2910 withholds re-entry from "an effect function that raised", and a `RecoveryFailed` from an inverse is not that (see `Origin`). `"none"` = Line 3 alone (idempotence: `target == recorded`); `"record"` = Line 4 then Line 5 (target updated, no task — the inertial no-op); `"load"` = Lines 6–8; `"unload"` = Lines 9–11. **A failed fiber returns `"record"`, never `"none"`:** Line 4 is unconditional once Line 3's guard passes, so a failed fiber keeps recording what it would be running against — which is what `inspection.explain()` and the loader's revision path want, and what gives §4.4's "`quiet` admits a failed fiber whatever its target view" (line 2911) any content. What the outcome withholds is **re-entry** (line 2910: "an effect function that raised is not retried against an unchanged environment"), which is Line 5's business: `failed=True` collapses **both** the `"load"` and the `"unload"` branches to `"record"`. Collapsing `"unload"` too is not an extra rule but the honest consequence of R-G: a failed fiber is already INACTIVE holding nothing (Corollary 69), so there is no deactivation left to perform and spawning one would be an L-Leave out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, which no rule permits. Its only exit is the loader's revision composite, and because its `θ` is `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` that composite's O-Remove premise is satisfiable — the whole point of R-G. |
| `ReloadExit` | `type ReloadExit = Literal["active", "chain_unload"]` | — |
| `BindingTest`, `binding_test` | `def binding_test(held: Mapping[Key[Any, Any], AbstractSet[Realm]]) -> BindingTest` | Line 5's realm test from the slots a change was at (Algorithm 5 Lines 19 and 25, §10.1), as a value that names those slots so `notify` can widen it (§12.5). |
| `readers` | `def readers(realms: AbstractSet[Realm], rows: Iterable[Candidate]) -> frozenset[Uid]` | The rows that declare any key resolving to one of `realms` (§12.5). |
| `decide_reload_exit` | `def decide_reload_exit(*, target: Target \| NoTarget, started_against: Target \| NoTarget, raised: bool, stale: bool = False) -> ReloadExit` | **Algorithm 5 Lines 17–23.** `"active"` only when equal and nothing raised; `"chain_unload"` otherwise, "regardless of whether the new target is ⊥ or a different set of providers" (line 3221). A raise forces `"chain_unload"` (§4.4 Failure, line 2905: "a raise exits `Reloading` by the route of an aborting L-Divert whose premise on the target view is dropped"). |
| `UnloadExit` | `type UnloadExit = Literal["inactive", "chain_reload"]` | — |
| `Origin` | `type Origin = Literal["none", "iteration", "recovery"]` | **where a carried outcome came from.** §4.4's withholding clause is specific: "an **effect function** that raised is not retried against an unchanged environment" (lines 2909–2910). A `RecoveryFailed` from an *inverse* is a case the paper is silent on, and conflating the two would let one bad inverse permanently withhold re-entry from a fiber whose environment is fine — a rule with nothing behind it. The fiber keeps both the error (`outcome`) and its origin, and `inspection` reports them separately. **Declared in `model` and re-exported here** (corrected at wave 1): `model.FiberLike.origin` is typed with it and `model`'s §3.1 row is `["effects", "errors", "keys"]`, so `model` may not import `decisions`. §1.8b's row table is the single source for every row, and `cordis.decisions.Origin` still resolves. |
| `decide_unload_exit` | `def decide_unload_exit(*, target: Target \| NoTarget, outcome: BaseException \| None, origin: Origin) -> UnloadExit` | **Algorithm 5 Lines 29–34.** `"inactive"` when `target is NoTarget`, or when an outcome of origin `"iteration"` is carried; `"chain_reload"` otherwise — **including when the only outcome is a `"recovery"` failure and the target has meanwhile returned**, which is the one case the two-argument form got wrong. There is still no third branch: under **R-G** a failure is INACTIVE plus an outcome, and it is an *iteration's* raise that withholds the chain back into reload (line 2909). `decide_refresh`'s `failed` parameter keys on the same distinction, so a recovery failure records and re-enters where an iteration failure records and does not. |
| `Frame` | `@dataclass(frozen=True, slots=True)` `class Frame:` `uid: Uid`; `committed: View \| None`; `inject: frozendict[...]`; `is_root: bool`; `same_realm: bool = True` | one step of Algorithm 6's walk. `same_realm` says the frame's fiber resolves the accessed key to the realm the accessing context does (§2.6) |
| `resolve_access` | `def resolve_access(frames: Iterable[Frame], key: Key[V, Any], /) -> Impl[V]` | **Algorithm 6 Lines 3–7** as a pure walk over an already-materialized chain. Returns the `Impl` (the caller reads `.value`, applying the key's `view` if it declares one — OD-5), so the read goes *through* the shared record, per **R-C**. Raises `InactiveAccess` (Line 5) or `UndeclaredAccess` (Line 6); never returns a sentinel (line 3330: the proxy "enforces the coeffect specification `d` at the point of use", in contrast to `ctx.get`, which "never fails"). Both name the frame by **uid**, which `Context.__getitem__` resolves to a fiber when it re-raises (§1.10a). **A chain that runs out with no root frame raises `UndeclaredAccess`** (settled at wave 3, on a point the design and Algorithm 6 are both silent about: the printed `repeat` terminates at Line 6, so the case is unreachable there, but a pure function over an `Iterable[Frame]` can be handed any chain). "The walk found no declaration" is the answer Line 6 gives, a sentinel is ruled out by line 3330. `UndeclaredAccess` names the **first** frame, the accessor, at the root and on an exhausted chain alike (§11.25). |

### 1.8 `cordis.calculus` — the rules as a pure, per-step relation (§4.2, §4.3)

An executable model of the calculus over an immutable state: **ten rules** — the nine of §4.2 plus
§4.4 Failure's `L-Divert-Fail`, held outside the `NINE` constant — and the §4.3 predicates. It is
the oracle the invariants suite checks the shell against. It reuses `decisions`' predicates rather
than restating them, so the two cannot disagree about *decision* content — only about how the state
is threaded. It is a **per-step** relation: what is stated over whole histories lives one layer up,
in `trace` (§1.8b).

| Name | Signature | Paper construct |
|---|---|---|
| `Row` | `@dataclass(frozen=True, slots=True)` `class Row:` `inject`, `provide`, `apply`, `parent: Uid \| Root`, `table: Store`, `retired: bool`, `state: FiberState`, `remaining: tuple[...]`, `accumulator: tuple[...]`, `committed: View \| None` | `⟨d, p, e, π, σ, τ, θ⟩` (Definition 49). `remaining`/`accumulator` carry `θ`'s `i` and `g` as tuples of symbolic steps so a history is replayable and comparable. |
| `Root` | `Root = sentinel("Root")` | the `root` marker of Definition 49 |
| `State` | `@dataclass(frozen=True, slots=True)` `class State:` `fibers: frozendict[Uid, Row]`; `next_uid: Uid` | `γ`, with `F_γ` (Definition 50, eq. 45) |
| `Invertible` | `@dataclass(frozen=True, slots=True)` `class Invertible:` `forward`, `backward`, each `(value, argument) -> value` | an operation of `𝒜_k` (eq. 30) whose inverse reads the argument alone, carried by an operate `Stage` as `op` (§12.9) |
| `Rule` | `Rule = Literal["O-Insert","O-Retire","O-Remove","L-Begin","L-Iter","L-Finish","L-Divert","L-Leave","L-Unload","L-Divert-Fail"]` — with `NINE: tuple[Rule, ...]` naming the first nine | the nine rules **plus** §4.4 Failure's route as a **tenth member held outside `NINE`**. Line 2905 makes a raise "exit `Reloading` by the route of an aborting L-Divert whose premise on the target view is dropped, the iteration rather than the environment choosing the abort" — the same rule with one premise dropped and an outcome written, so it is a `Rule` and not a side route. That is what lets `replay`, `transpose` and `delete_episode` skip a failing fiber's steps exactly as they skip any other, which Theorem 68's counterfactual and `test_access_error_is_a_failure` both need; and `NINE` keeps Lemma 59, Theorem 64 and `table1` stated over the nine proper. |
| `Step` | `@dataclass(frozen=True, slots=True)` `class Step:` `rule: Rule`; `uid: Uid`; `landing: bool = True`; `error: object \| None = None` | `step^t = r(n)` (Definition 58, eq. 51). `landing` picks L-Divert's alternative (the second premise's disjunction, line 1870); `error` is the `Ξ` value an `L-Divert-Fail` step carries, as a plain symbolic token so a step stays comparable and hashable. |
| `applicable` | `def applicable(state: State, step: Step, /) -> bool` | each rule's premises as printed (lines 1747–1878), **with §4.4 Failure's two amendments taken together**: `L-Divert-Fail` as the tenth rule, and **L-Begin requiring an error-free fiber** — paper lines 2909–2911 state both in one sentence ("The outcome withholds re-entry: L-Begin is read as requiring an error-free fiber, so an effect function that raised is not retried against an unchanged environment, and `quiet` admits a failed fiber whatever its target view"). Taking the `quiet` amendment without the L-Begin one leaves a quiescent state offering an L-Begin that `decisions.decide_refresh` answers `"record"` for and the shell never takes — a guaranteed conformance divergence, which is what U9's review found and fixed. Three further premises are carried and each is cited in `applicable`'s docstring: `L-Divert-Fail` requires `step.error is not None` (a step carrying no error is no raise, and admitting one let it write `outcome ← ⊥`, which no rule does: line 2912's "a retry is a revision"); and a forward step requires its iteration to *yield*, which is L-Iter's and L-Finish's printed third premise read at the one form of Definition 56's grammar that can fail to — Definition 52's instantiation, "subject to the freshness premise of O-Insert" (lines 1776–1777) together with Table 1's note (lines 2051–2053) carrying the rest of that O-Insert row's premises, the **provision** premise included. Without that last one an instantiation of a component providing an already-provided key wrote a second claim on it, breaking Definition 63 clause (2) by an *applicable* step — i.e. falsifying Theorem 64, the claim the module exists to check. |
| `quiet` | `def quiet(state: State, /) -> bool` | eq. 49 with §4.4's amendment (a failed fiber is quiet whatever its target view), as a projection to `decisions.quiet` rather than a second reading of it. Declared here because §4.1's `test_cordis_inspection.py` row and U17's acceptance both name `calculus.quiet`; `"quiet"` is in `calculus.__all__`. With `applicable`'s L-Begin amendment above, Theorem 73(1) holds in both directions: `quiet(γ)` implies `enabled(γ) == ()`. |
| `apply_step` | `def apply_step(state: State, step: Step, /) -> State` | the conclusion. Factored as Definition 58's `γ^{t+1} = edit^t(Ψ^t(γ^t))`: `state_map(state, step)` then `edit(state, step)`, both total functions of `(step, state)` alone. |
| `state_map` / `edit` | `def state_map(state: State, step: Step, /) -> State` / `def edit(state: State, step: Step, /) -> State` | `Ψ^t` and `edit^t` (Definition 58, eqs. 52–53) — Table 1's write inventory |
| `enabled` | `def enabled(state: State, /) -> tuple[Step, ...]` | every applicable lifecycle step; the no-deadlock search of Theorem 73(1). `L-Divert-Fail` is offered only for a refused instantiation (§12.10) |
| `active_set` | `def active_set(state: State, /) -> frozenset[Uid]` | `{n : θ_n = Active}` |
| `sigma` | `def sigma(state: State, /) -> Store` | `σ_γ`, eq. 46 — union over **ACTIVE** fibers only |
| `sigma_at` | `def sigma_at(state: State, keys: AbstractSet[...], /) -> Store` | `σ_γ^S`, eq. 47 — union over **every** fiber, restricted to `S`. Distinct from `sigma` by which *fibers* contribute, not by which keys (Definition 51). |
| `well_formed` | `def well_formed(state: State, /) -> bool` | Definition 63's four clauses — checked after every step, not only at quiescence (Theorem 64). **It needs no exemption for a failed row, and must not be given one.** R-G leaves a failed fiber at `θ = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` with a recomputed, possibly non-⊥ `target`, which could look like a violation; it is not. Definition 63 (lines 2196–2200) reads: (1) `π_n ∈ dom(F_γ) ∪ {root}`; (2) `m ≠ n ⇒ p_m ∩ p_n = ∅`; (3) `installed_n(γ) ⇒ ω_n` total on `d_n` and valued in `dom(F_γ)`; (4) `installed_n(γ) ∧ k ∈ d_n ∧ ω_n(k) = m ⇒ installed_m(γ)`. **`target` appears in no clause**, and (3) and (4) are both guarded by `installed_n`, which is false for an `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` fiber — so they are vacuous for a failed row, whose `ω` is `⊥` anyway after Line 28. Clauses (1) and (2) read `π` and `p`, which a failure never touches. This is recorded here because U9 writes `well_formed` three waves before U19 runs it against the `FAILING` catalogue, and an implementer who "fixed" it with an exemption would weaken Theorem 64 for every fiber. |
| `precedence` | `def precedence(components: Iterable[Component[Any]], /) -> frozendict[...]` | `n ≺ m ≔ p_n ∩ d_m ≠ ∅` (Definition 72). The index is left open here; wave 1 ships `frozendict[str, frozenset[str]]` keyed by **component name**, because a `Component` has no uid before it is instantiated; a name a later component repeats is numbered (`setup#2`), so each component is a vertex of its own. U9 owns the choice and `acyclic` takes whatever `precedence` returns. |
| `acyclic` | `def acyclic(graph: frozendict[...], /) -> frozenset[...] \| None` | returns a cycle or `None`. An **assumption** of Theorems 73 and 80, not something either delivers; nothing in the runtime checks it (see §7 X-3). |
| `support` | `def support(state: State, /) -> frozenset[Uid]` | `A` of Definition 74, the recursion along `⊲` over `(τ, π, d, p)` alone |
| `Row.outcome` | `outcome: object \| None` | §4.4's error, carried as a field beside `state`, never as a state tag (**R-G**). It carries **no `origin`**: the calculus models an iteration's raise (`L-Divert-Fail`) and nothing else, because a `RecoveryFailed` is a host concern with no rule behind it (§1.7's `Origin`, §2.9). The conformance test therefore compares the shell against the calculus over the `FAILING` catalogue's *iteration* failures, and the shell's `"recovery"` outcomes are outside what it checks — stated here so the exclusion is a decision rather than a gap a reader finds. `vestigial()`'s `θ_n = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` clause, O-Remove's premise and `quiet`'s first clause therefore all hold for a failed row, and `applicable("O-Remove")` accepts one — without which §4.4's revision composite, failure's only exit, could not be modelled at all. |
| `store_equiv` / `state_equiv` / `projection_equiv` | `def store_equiv(a: State, b: State, eq: EqLookup, /) -> bool`; `def store_equiv_at(a: State, b: State, keys: AbstractSet[Key[Any, Any]], eq: EqLookup, /) -> bool`; `def state_equiv(a: State, b: State, eq: EqLookup, /) -> bool`; `def projection_equiv(a: State, b: State, keys: AbstractSet[Key[Any, Any]], eq: EqLookup, /) -> bool`, with `type EqLookup = Callable[[Key[Any, Any]], KeyEq[Any]]` | `≃_K`, `≃_S` and `≃` (Definition 33 lifted, eq. 54). **Every one takes a per-key `≃_k`** and compares values through it, never with `==`: lines 2416–2419 reject `==` outright ("a monotone allocator is not rewound, a heap's layout free does not restore"), and every §4.3 property is stated up to `≃_K`, so comparing with `==` would be testing a strictly stronger and sometimes false claim. **The lookup is the caller's, and `calculus` ships no default** (settled at the wave-5 integration, where this row read "the default lookup reads `Key.eq` and falls back to `==`" and was taken for a promise of a function; U9's own deliverable row in §5 enumerates these four and names no such function, and U1's exhaustive alias-and-declaration list does not carry one either). The *conventional* lookup — `key.eq or (==)` — is four lines each suite writes for itself, and each one that does is a different reading: `..._trace.py` and `..._independence.py` both define it and both also define a deliberately `≃`-free lookup beside it, because a test that **contrasts** the two readings needs the `==` one as a first-class argument. A shared default would be used where the contrast is the subject and quietly weaken it. `≃_K` compares the tables and ignores every control field; `≃` adds the registry domain and the control fields; `≃_S` restricts to `keys`. These four are what every §4.3 property test uses. |
| `vestigial` | `def vestigial(state: State, /) -> frozenset[Uid]` | Lemma 62's entries that no premise and no projection can see: retired, `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, empty-tabled and childless |
| `rename` | `def rename(state: State, bijection: Mapping[Uid, Uid], /) -> State` | Lemma 61's equivariance under a uid bijection, as an operation rather than an assertion, so Theorem 80's "up to a uid renaming" is a computation |

### 1.8b `cordis.trace` — histories as values (§4.3's transpositions, deletions and replays)

`calculus` can assert Theorem 64 and Lemma 59 one step at a time. Four results cannot be stated
that way at all, because they are stated over **traces**: Theorem 68 compares the accumulator at
`γ^u` against `(Ψ^{t_l} ∘ ⋯ ∘ Ψ^{t_1})(γ^b)`, the state maps of the other fibers' steps with
fiber `n`'s own left out; Lemma 78 transposes two adjacent steps; Lemma 79 erases a closed episode; Theorem 80(1)
canonicalises a trace. None of them is expressible against mutable fibers and asyncio tasks, which
is exactly why the present package's invariants test can only assert at `settle()` points. This
module is the missing primitive set, and it is pure. Its gate row is the one in **§3.1** and is not
restated here: §3.1 is the table U1 writes into `pyproject.toml` and is the single source for every
row, because under `strict = true` an under-declared row fails the gate and two statements of one
row is exactly how a row ends up under-declared.

| Name | Signature | Paper construct |
|---|---|---|
| `Trace` | `@dataclass(frozen=True, slots=True)` `class Trace:` `initial: State`; `steps: tuple[Step, ...]` | a history `γ^0, step^0, γ^1, …` (Definition 58), stored as its seed plus its steps because every state between is a function of them |
| `states` | `def states(trace: Trace, /) -> tuple[State, ...]` | the induced `γ^t` sequence; `applicable` is asserted at each |
| `episodes` | `def episodes(trace: Trace, uid: Uid, /) -> tuple[Episode, ...]`, `@dataclass(frozen=True, slots=True) class Episode:` `uid: Uid`; `begin: int`; `end: int \| None` | one fiber's L-Begin→L-Unload spans; `end is None` is an open episode. Lemma 79's "closed episode" and Theorem 70's "strictly brackets" are both read off these. |
| `replay` | `def replay(trace: Trace, /, *, skip: AbstractSet[Uid] = frozenset(), window: tuple[int, int] \| None = None) -> State` | re-applies the steps, **omitting those that act on a skipped fiber**. Raises `Violation` if a retained step is not `applicable` in the replayed state, which is itself the content of Lemma 60. **It is Theorem 68's counterfactual only where it does not raise**: eq. 55 composes state maps, which have no premises, and omitting a provider leaves a dependent's L-Begin without one. `..._invariants.py` composes `calculus.state_map` itself for that reason. |
| `transpose` | `def transpose(trace: Trace, index: int, /) -> Trace \| Violation` | Lemma 78: swap `step^t` and `step^{t+1}` when they act on different fibers and are independent, refusing with the clause that blocks it otherwise. Clause (1)'s independence is checked (§12.11) |
| `delete_episode` | `def delete_episode(trace: Trace, episode: Episode, /) -> Trace` | Lemma 79: drop every step acting on `uid` within `[begin, end]` |
| `canonicalise` | `def canonicalise(trace: Trace, /) -> Trace` | Theorem 80(1)'s canonical form, by repeated `transpose` to a fixpoint |
| `bound` | `def bound(trace: Trace, /) -> frozendict[Uid, int]` | Theorem 73(2)'s `S(n) ≤ (K+3)(V(n)+1)` per fiber, as a computed budget the random-history suite fails against rather than hanging |
| `writes` | `def writes(before: State, after: State, /) -> frozenset[Cell]`, `@dataclass(frozen=True, slots=True) class Cell:` `uid: Uid`; `kind: CellKind` | one step's write inventory, as data |
| `table1` | `def table1(rule: Rule, /) -> frozenset[CellKind]`, `CellKind = Literal["inject","provide","apply","parent","table","retired","state","remaining","accumulator","committed","outcome"]` | **Table 1 as data.** Lemma 59 (lines 2070–2092) then becomes one mechanical check — `writes(γ^t, γ^{t+1}) ⊆ table1(step^t.rule)` after every step — instead of six hand-written assertions, and a rule that grows a write is caught by the table rather than by a reviewer. |
| `Violation` | `@dataclass(slots=True)` `class Violation(Exception):` `claim: str`; `citation: str`; `detail: str`; `def __str__(self) -> str` | a failed check carrying **the paper clause it failed**, so a report names "Lemma 59(5), paper.txt:2088" rather than an assertion line number. **Not `frozen=True`** (corrected at the wave-5 integration; an earlier draft of this row asked for it): an exception cannot be a frozen dataclass, because the generated `__setattr__` refuses *every* assignment and `contextlib._GeneratorContextManagerBase.__exit__` assigns `__traceback__` from Python, so a `Violation` raised inside any `@contextlib.contextmanager` body is destroyed and re-raised as `dataclasses.FrozenInstanceError: cannot assign to field '__traceback__'` — the claim, citation and detail lost, and a failing check pointing at the wrong thing. The usual escape is closed too: `@dataclass(frozen=True)` over a class defining its own `__setattr__` raises `TypeError: Cannot overwrite attribute __setattr__`. `slots=True` plus the generated `__eq__` keep the value semantics `frozen=True` was buying; what it takes with it is `__hash__`, which nothing in the paper's results needs of a failed check. **`__str__` is required, not decoration**: a dataclass's `__init__` never calls `Exception.__init__`, so `args` stays empty and the default rendering of an escaping `Violation` is the bare word `cordis.trace.Violation` with all three fields — the whole reason the class exists — invisible in every traceback and pytest report. It returns `claim (citation): detail`. |

**Three constraints U9 imposed on this module and on U19, recorded here so U14 inherits them with
the code rather than rediscovering them** (wave-4 integration; the first is also in `calculus`'s
own module docstring):

- **A `Step` is `==`-comparable but not reliably hashable**, although §1.8 calls `Step.error` "a
  plain symbolic token so a step stays comparable and hashable". `Step.insert` reaches `Spec.apply`
  and so a `Stage` payload, which a test legitimately fills with an unhashable value. So
  `transpose`, `canonicalise` and `delete_episode` must key on a **trace index**, never put a
  `Step` in a `set` and never use one as a dict key.
- **An uninterpretable token in `Row.apply`/`Row.remaining` is the unit iteration**: it writes
  nothing, yields no inverse, and threads through every rule — green and vacuous. A *partial*
  `calculus.Stage` is not in that class: an instantiation stage missing `spec` or `uid` fails
  `applicable`'s premise and the fiber then refuses every forward step. If the uninterpretable case
  should be loud too, the place to change it is `calculus._yields`, not a caller here.
- **U19's conformance projector owes each instantiation stage the uid the runtime actually drew**
  (`Stage("instantiate", spec=…, uid=<drawn uid>)`) and each inserted fiber a
  `calculus.Spec(inject=…, provide=…, apply=<the stage tuple>)` on the `Step`. Without the recorded
  uid the calculus cannot compute that instantiation's inverse. Also: `calculus.rename` raises
  `ValueError` on a mapping that is not injective on `dom(F_γ)` (the identity on untouched names
  included), so Theorem 80's bijection search must pre-filter — compare
  `len({bijection.get(u, u) for u in state.fibers})` against the number of fibers — or catch it.

### 1.9 `cordis.engine` — Algorithm 1's shell

| Name | Signature | Paper construct |
|---|---|---|
| `Guard` | `type Guard = Callable[[], bool]` | the `guard` parameter — **one engine, two guards** (line 3100–3101: the component level "reuses the same `execute` with a guard that tests the stability of `fiber.target` instead of `armed`") |
| (`Accumulator`) | declared in `effects` (§1.3) | the cell `arm` writes at Line 17 and the sink `execute` folds into. That `engine` only *takes* them is the entire reason `engine` needs no knowledge of `Context` or `Fiber`. |
| `Spawn` | `class Spawn(Protocol):` `def __call__[T](self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False, eager: bool = False) -> asyncio.Task[T]` | the task factory, **a parameter and never a module-level call**: `engine` must not reach for `create_task`, `ensure_future` or `TaskGroup` itself (§1.10c). It is a **callable `Protocol` rather than a `type` alias** because it must be generic in the coroutine's result: `arm` spawns `execute`, whose result is `BaseException \| None` and not `None`, and a non-generic `Callable[[Coroutine[Any, Any, None]], asyncio.Task[None]]` makes both the call and the result's use strict-mypy errors in U8 and in U13's `Runtime`. (A generic `type Spawn[T] = ...` alias would have to be written out at every use site; the `Protocol` carries the quantifier where it belongs.) |
| `execute` | `async def execute(callback: Callback, guard: Guard, sink: Accumulator, /, *, epoch: int \| None = None) -> BaseException \| None` | **Algorithm 1 Lines 1–8**, plus the failure refinement of §4.4 (line 2903: "an iteration may raise an error in place of yielding a triple"). **It writes each inverse into the caller-supplied `sink` as that inverse is produced and returns only the raise, if any.** It does not own, build or hand back a `Chain`. That is a deliberate change from Algorithm 1 Line 8's `return inverse` and it is what makes the whole chain cancellation-safe: a propagating `BaseException` returns no value, so a function that owned the accumulator as a local would discard every inverse the completed iterations produced and leave what they installed unrevertible for good — breaking Corollary 69 and contradicting OD-6's own stated guarantee that "nothing installed is unrecoverable". With a sink, every inverse is recorded **before any later await**, so a cancellation at any point leaves the chain complete and applicable. A `CancelledError` is **re-raised, never returned** (OD-6); an ordinary raise is returned, so `reload` can route it through §4.4's Failure path. |
| `attempt` | `async def attempt(callback: Callback, guard: Guard, sink: Accumulator, /, *, epoch: int \| None = None) -> BaseException \| None` | `execute` for a task the runtime owns, and what `reload` and `arm` call: a `CancelledError` the task was not asked for is returned as a `StrayCancellation`, the component's raise (§11.19). |
| `landing` | `def landing(episode: Accumulator, /) -> Accumulator \| None` | where the registration of an armed effect's in-flight step goes once its fiber stopped taking inverses, or `None` (§11.21). |
| `arm` | `def arm(accumulator: Accumulator, callback: Callback, spawn: Spawn, on_raise: Callable[[BaseException], None], /, *, label: str \| None = None, grace: float = DISPOSE_GRACE, eager: bool = False, episode: Accumulator \| None = None, leaving: Callable[[], bool] = lambda: False) -> Dispose` | **Algorithm 1 Lines 9–18.** Synchronous; spawns the task through `spawn` and returns `dispose`. With `eager=True`, which `Context.effect` passes, the callback has run up to its first suspension by then (§11.16). It owns an `Accumulator` of its own for the effect's own inverses and pushes `dispose` onto the caller's `accumulator` (Line 17). `on_raise` is how a raise from the callback **reaches the fiber at the moment it happens** rather than at disposal (§2.1); `Context.effect` passes the fiber's failure route. Reentrant disposal is detected by **task identity** (§2.1). |
| `Dispose` | `type Dispose = Callable[[], Coroutine[Any, Any, None]]` | the handle Algorithm 1 Line 18 returns and `ctx.effect`/`ctx.set` hand back. **Declared in `effects` and re-exported here** (corrected at wave 1, the same reason as `Origin` in §1.7): `model.ContextLike.effect` returns it and `model` has no `engine` row. It is character-for-character identical to `effects.Composite`, which is why `effects` is where it can live. |

### 1.10 the shell — `cordis.context`, `cordis.fiber`, `cordis.registry` (Algorithms 2–6)

**Three modules by R-E**, with no edge between any two of them except the one-way concrete pair
`registry → {context, fiber}`. Every decision any of them takes is a call into
`decisions`/`coeffects`/`effects`; every type any two of them share is declared in `model`.

#### 1.10a `cordis.context` — `Context` (Algorithms 2, 4, 6)

```python
class Context:
    """Γ∞ (Definition 28) — the first-class context (Table 2). Immutable to every
    public operation: deriving one (isolate/intercept/use) returns a new Context and
    writes nothing on the old; the mutable state lives in the Runtime and in the Fiber.

    The sharing rule (§1.4): the value store is reached through self._host and is
    SHARED by reference across the whole lineage; _realms, _intercepts and _tags are
    per-Context OVERLAYS resolved through self._parent_ctx, so a child overrides only
    what it set and an ancestor's later write is visible through every descendant
    (Algorithm 7's delimiter mechanism, eq. 64).

    The one writer is _rewrite, a private loader-only mutator (below)."""

    # read-only properties, never settable
    @property
    def fiber(self) -> FiberLike: ...  # ctx.fiber (Algorithm 6 Line 2)
    @property
    def host(self) -> HostLike: ...  # the runtime, as a protocol
    @property
    def registry(self) -> Mapping[Uid, FiberLike]: ...  # ctx.registry = dom(F_γ) (Table 2)

    # Algorithm 7's δ_k, deliberately not reachable through __getitem__
    def tag(self, key: Key[Any, Any], /) -> object: ...
    def derive_for(self, fiber: FiberLike, /) -> Context: ...  # Algorithm 4 Line 8

    # Algorithm 7 Lines 6 and 8, and §5.2.1's `metadata` change: the ONE mutator.
    # NOT called directly by the loader: it is reached through
    # Runtime.rewrite_context, so "loader-only" is a property of the import
    # graph rather than of prose. Public, not _private, because registry.py
    # calls it and `under-exposed-access` forbids reaching into another
    # module's _names (cordis's own tests included).
    def rewrite(
        self,
        *,
        realms: Realms | None = None,
        intercepts: Intercepts | None = None,
        tags: frozendict[Key[Any, Any], object] | None = None,
    ) -> None: ...

    # -- the one primitive (Algorithm 1 / Table 2 effectΓ(e)) -------------------
    def effect(self, callback: Callback, /, *, label: str | None = None) -> Dispose: ...

    # -- coeffects (Algorithm 2) ------------------------------------------------
    def get[V](self, key: Key[V, Any], /) -> V | None: ...
    def set[V](self, key: Key[V, Any], value: V, /) -> Dispose: ...

    # -- derived contexts (Definition 23; Definitions 25, 27) -------------------
    def isolate(self, key: Key[Any, Any], realm: Realm | None = None, /) -> Context: ...
    # `isolate` of every key but the exposed ones, keys nothing has named yet among them (§2.6).
    def seal(self, expose: Iterable[Key[Any, Any]] = (), /) -> Context: ...
    def intercept[M](self, key: Key[Any, M], metadata: M, /) -> Context: ...

    # -- instantiation (Algorithm 4) -------------------------------------------
    # PEP 696 default plus an explicit `| None`: `config: C = None` on a bare type
    # parameter is a strict-mypy error ("Incompatible default for parameter
    # 'config' (default has type 'None', parameter has type 'C')"), verified.
    # `cell` is §1.5's `config`-delivery route, and the reason `bind_cell` has a
    # caller at all (added at the wave-6 integration): `use` builds the
    # Instantiation itself, so the loader's prepared ConfigCell - which §1.13 says
    # `Instantiation.apply_for` closes over - has to come in here. `config` and
    # `cell` are the two alternatives of one argument and passing both is refused.
    def use[C = None](
        self,
        component: Component[C],
        config: C | None = None,
        /,
        *,
        cell: ConfigCell[C] | None = None,
    ) -> FiberLike: ...

    # -- declared access (Algorithm 6) ----------------------------------------
    def __getitem__[V](self, key: Key[V, Any], /) -> V: ...
    def __contains__(self, key: object, /) -> bool: ...
```

| Member | Paper construct and contract |
|---|---|
| `Context.effect` | `effectΓ(e) → ctx.effect(callback)` (Table 2). Synchronous; returns the dispose handle **before** the callback's first step has necessarily run (Algorithm 1 Line 18). Delegates to `engine.arm(self.fiber.dispose, callback, self.host.spawn, self._failed, label=label)` — which is how "every context mutation in Cordis flows through a single primitive" (line 3046) is realized: `set` and `use` call it, nothing else mutates. **The `Context` holds no accumulator of its own**: it reads the one on `self.fiber`, so Algorithm 1 Line 17's write and Algorithm 5 Line 26's `await fiber.dispose()` are provably the same slot and an inverse registered by a nested `ctx.effect` can never be stranded. `self._failed` is the `on_raise` hook: a raise from an armed callback **reports to the fiber when the task completes** — the error is recorded as `outcome` with origin `"iteration"` and the fiber takes the ordinary failure route, `host.divert(fiber, NoTarget)` — rather than sitting in the completed task's value until teardown re-raises it mislabelled as a recovery failure (§2.1). Without that, a plugin whose `ctx.effect(start_server)` raised `ConnectionRefused` would read as healthy and `inspection` would show no outcome. Raises `DeadContext(self.fiber, self.fiber.state)` if the fiber is UNLOADING or INACTIVE (OD-7), **synchronously and before it calls `arm`** — corrected at the wave-3 integration, where U8's review found the ordering constraint that settles it: a refusal raised at `arm`'s Line-17 push would land *after* `spawn`, so the effect would already be armed and running with its inverses in an `Accumulator` nobody can reach, which is OD-6's one prohibition. So the check is this method's, it precedes `arm`, and nothing is spawned when it fires. **Where that leaves the per-episode guard, stated rather than implied:** §1.3's epoch separates episodes, and its one realization is `execute`'s `epoch=` keyword on `reload`'s path — `ctx.effect` has no channel to the epoch of the episode its *caller* belongs to (`fiber.ctx` is built once at instantiation and reused across episodes, so a `Context`-held epoch would be the one captured at creation and stale after the first teardown), so what `ctx.effect` refuses is the state. A leftover background task of a closed episode that calls `ctx.effect` while the fiber is LOADING or ACTIVE again is therefore **not** refused, and the only mechanism that would reach an arbitrary caller is a per-episode `ContextVar` bound by `reload` around `execute` — not built, out of this phase's scope, and recorded here as the owner's call. **`Context.effect` still owes `Accumulator.push`'s own refusal its fiber identity** (settled at wave 2) wherever one does reach it: `push` raises `DeadContext(None, ...)` because the cell deliberately holds no back-reference to its fiber — that is what lets `model.FiberLike` type `dispose: Accumulator` while `effects`' §3.1 row stays `["errors"]` — so its message reads "fiber None registered an effect while a closed episode (epoch 0, now at epoch 1)". `push`'s signature stays as §1.3 fixes it; the caller that *does* know the fiber catches the `DeadContext` and re-raises it naming `self.fiber`, per §1.1's message convention. |
| `Context.get` | Algorithm 2 Lines 1–3. **Never raises** (line 3330). Returns `None` for an absent binding, which is the "returns the bound value or nothing" of that line; it performs **no check against `d`** — so an author who uses `get` where enforcement matters silently loses Algorithm 6 (author obligation). Applies the key's `view` with `effective_metadata` when the key declares one (OD-5). |
| `Context.set` | Algorithm 2 Lines 4–12 — **one `ctx.effect` call**, not a bare mutation (line 3118: "coeffect provision is a `ctx.effect` call and inherits its automatic tracking and recovery"). **Definition 20's preconditions are checked eagerly, synchronously, in `set` itself, before any effect is registered**: the realm is resolved once and `coeffects.plan_set` either returns it or returns `AlreadyProvided`/`UndeclaredProvision`, which `set` **raises to its own caller**. This is the ruling the design has to make and makes here: a check written inside the callback runs in the task `ctx.effect` spawned, so `set` has already returned, the exception reaches nobody, and CPython reports only "Task exception was never retrieved" at GC — while Definition 20 requires the violation be signalled as an error *producing no transition*, and a fiber whose provision silently failed would still reach ACTIVE with `dom(σ_n)` missing a key of `p_n`, so Definition 76's totality fails unnoticed and Lemma 77 and Theorem 80 lose their hypothesis. Eager and synchronous closes that. The callback then performs the already-decided install and **re-checks** the slot; if the realm was taken in the window between, the callback raises, which is §4.4's Failure route proper (an environment refusing) and lands the *providing* fiber INACTIVE with an outcome. The callback and its inverse both close over the one resolved realm (OD-4). Install → `notify` → return the inverse; the inverse deletes → `notify` (Lines 7–8, 10–11: the mutation always precedes its notification, so a dependent is never classified against a half-applied state). **`set` owes the `UndeclaredProvision` its fiber identity** (settled at wave 2): `plan_set`'s signature receives the attempting fiber's `provide` *set*, never the fiber, so it returns `UndeclaredProvision(key, None)` and the rendered message says "fiber None provided 'cache', which it does not declare". Widening `plan_set` would put a shell shape into a pure module and edit a §1.4 signature; so `Context.set` re-raises instead — `if isinstance(decided, UndeclaredProvision): raise UndeclaredProvision(key, self.fiber)` — which is one line in the unit that holds `self.fiber` anyway. (`AlreadyProvided` needs nothing: its `provider` is recoverable from the store's `Impl.fiber`.) |
| `Context.isolate` | `isolate(k, r)` (Definition 25). **Derived realization** (Definition 23): a fresh `Context` with `realms = derive_realm(...)`; the parent is untouched, nothing is tracked, no inverse exists, and no `notify` fires — "discarding the child context suffices" (line 3170). `realm=None` draws a fresh `Realm()` (line 3171: "or a freshly generated symbol by default"). No precondition. |
| `Context.intercept` | `intercept(k, ν)` (Definition 27). Same derived shape; a **merge** with `ν` taking priority, never an overwrite. The child's overlay holds `ν` alone and the merge is made at each read (§11.23). Never reloads anything (line 3415: "interception metadata is consulted at read time and needs no reload"). |
| `Context.use` | **Algorithm 4.** `use` itself is pure bookkeeping: `bind_config(component, config)` → an `Instantiation` → `host.instantiate(self, spec)`, which draws the uid, builds the `Fiber` (Line 7), derives `fiber.ctx = self.derive_for(fiber)` (Line 8) and binds `fiber.apply = spec.apply_for(fiber.ctx)` (Line 9) — then `self.effect(callback)` (Line 10) and `return fiber` (Line 11). Constructing nothing itself is what keeps `context.py` free of a concrete `fiber.py` import (R-E). **O-Insert's disjointness premise is checked eagerly in `use`**, at `(key, realm)` pairs (§4.4 line 2927), raising `ProvisionConflict` to the caller for the same reason `set`'s check is eager. **The registry insertion is inside the callback, not before it.** Table 2 (line 3023) reads Algorithm 4's `callback` as O-Insert and the closure it returns as O-Retire, and Algorithm 1 Line 4 consults the guard *before* the first step — so a `ctx.use` on an already-disarmed parent effect must leave the child "never applied". An eager insert would instead leave that fiber in the registry holding its provision claim against O-Insert's `∀m. p ∩ p_m = ∅` premise (line 1747) with no inverse to retire it, visible to `relied`, `quiet` and `plan_insert`, which all range over the whole registry. So the callback **re-checks the premise and then inserts** (raising on a loss of the race, which is the Failure route again) and calls `refresh(fiber)`; its inverse is the O-Retire closure of §2.4, which **writes `fiber.retired` and then diverts** (Definition 52: the yielded inverse is the O-Retire of the instantiated fiber). **That order is not a preference:** `plan_insert` has no `m ≠ n` conjunct and cannot have one, so a re-check run after the insertion sees the inserting fiber's own `Claim` and reports every non-empty provision as a conflict with itself (§2.4, corrected at the wave-3 integration). **`use` also owes `ProvisionConflict` its two fibers**, the third instance of the convention `set` and `effect` already carry: `plan_insert` returns a *uid* for the holder and `None` for the claimant, so `use` re-raises with `self.registry[holder]` where that uid is still registered and with the fiber being inserted as the claimant (at the eager check there is no claimant and `None` is the truthful answer). **`cell` is the second of two mutually exclusive ways `apply_for` is bound** (added at the wave-6 integration): `bind_config(component, config)` folds a frozen payload in, and `bind_cell(component, cell)` closes over the loader's one-slot `ConfigCell`, which is what §1.13's "one `ConfigCell` per entry, which `Instantiation.apply_for` closes over" asks for and the only way a prepared cell can reach `apply_for` at all — `use` builds the `Instantiation` itself, so while this keyword did not exist `bind_cell` had no caller anywhere and the loader shipped a `dataclasses.replace` wrapper whose `apply` ignored the folded payload. It carries §1.5's named Lemma 59(5) deviation, paid for at `Loader.apply_config`'s endpoint. Passing both a `config` and a `cell` is a `CordisError` naming the two routes rather than a silent preference. |
| `Context.__getitem__` | **Algorithm 6**, materializing the frame chain by walking `fiber.parent.fiber` and handing it to `decisions.resolve_access`, then reading `.value` off the returned `Impl` (applying the `view` of the `Impl`'s own key with `effective_metadata` if it declares one — OD-5, §11.24). The Python-native replacement for the TS `Proxy` `get` trap (line 3312); see OD-1. **It owes Algorithm 6's two refusals their fiber** (settled at the wave-3 integration, the fourth instance of the convention `set`, `effect` and `use` carry): `decisions.Frame` carries a `uid` and not a fiber — §1.7 fixes its fields and the walk is pure — so `resolve_access` raises `InactiveAccess(key, frame.uid)`/`UndeclaredAccess(key, frame.uid)` and `errors`' own renderer prints "fiber 3" where §1.1's contract is "#3 ('postgres')". So catch both here and re-raise. For Line 5 name `self.registry[uid]` when that uid is still registered, falling back to the bare uid: **resolving the uid rather than substituting `self.fiber` is the point**, since Line 5's failing frame is the nearest frame that *declares* the key, which may be an ancestor of the accessing fiber. For Line 6 name `self.fiber`, the accessor (§11.25). |
| the internal slots | `ctx[@@store]`, `ctx[@@isolate]`, `ctx[@@intercept]` and `ctx[δ_k]` become **private attributes**: `_store` lives on the `Runtime` (one shared table, per the §1.4 sharing rule); `_realms`, `_intercepts` and `_tags` are per-`Context` **overlay** frozendicts plus a `_parent_ctx` pointer, and every read of one walks the chain until a `Context` holds the key or the root is reached. They are deliberately **not** reachable through `__getitem__` — the `@@` notation is JS's answer to a string/symbol collision Python does not have (lines 2985–2987), and routing both through one subscript would let a coeffect key reach an opaque slot. The one slot the shell outside `context.py` needs, `ctx[δ_k]`, is the named method `tag(key)`. |
| `Context.rewrite` | **the one mutator on a `Context`, and the seam Algorithm 7 needs.** It replaces this context's own overlay for `realms`, `intercepts` or `tags` in place. Three logical call sites, every one of them routed through `Runtime.rewrite_context` (below): Algorithm 7 **Line 6** (the fresh delimiter tag per changed key), Algorithm 7 **Line 8** (`entry.ctx[@@isolate] ← ρ'`), and §5.2.1's **`metadata`** change (line 3415: "updated in place, as interception metadata is consulted at read time and needs no reload"). All three must be visible to contexts *already derived* from the entry's — including its fiber's children — which is exactly what eq. 64 asserts and what the overlay-plus-parent-chain resolution delivers; a derived context would not be the one those children already hold, and a copied table would not reach them. **It carries the same Lemma 59 exemption §2.7 states for Line 8**, and for the same reason: rewriting `ρ` on a live fiber rewrites `d_n`/`p_n` at pairs, which Lemma 59(5) forbids, so a per-step conformance check over `patch_isolation` is specified to fail and `test_patch_isolation_equals_revision` is what stands in its place. It is **public, not `_private`**, because another module calls it and `under-exposed-access` binds every module *and* cordis's own tests. **But the loader does not call it directly:** it goes through `Runtime.rewrite_context(ctx, …)` (§1.10c), which is the only caller. That keeps "loader-only" a property of the **import graph** rather than of prose — `registry → context` is already a concrete edge (R-E) and `loader → registry` already exists, so nothing is added to §3.1, while a `Context` method the loader called directly would be a live mutator on a class whose own docstring says "immutable to every public operation", enforced by nothing. It is named here so the Lemma 59 exemption has a single, findable subject rather than being spread over two prose paragraphs. |

#### 1.10b `cordis.fiber` — `Fiber` (Definition 49)

```python
class Fiber:
    """⟨d, p, e, π, σ, τ, θ⟩ (Definition 49) — the instantiation of a component."""

    uid: Uid  # n : 𝔑, fresh, never reused
    inject: frozendict[Key[Any, Any], Any]  # d
    provide: frozenset[Key[Any, Any]]  # p
    name: str  # for messages and explain()
    apply: Callback  # e, config already bound
    parent: ContextLike  # π via fiber.parent.fiber.uid
    ctx: ContextLike  # the derived realization (Definition 23)
    state: FiberState  # θ — four values (R-G)
    dispose: Accumulator  # the accumulator g, one cell per fiber
    committed: View | None  # ω, holding the store's own Impls
    target: Target | NoTarget  # the digest of target(γ, n)
    inertia: asyncio.Task[None] | None  # Future, inertia (§4.4)
    outcome: BaseException | None  # §4.4's error, beside state (R-G)
    origin: Origin  # where it came from (§1.7): "none" |
    #   "iteration" (withholds re-entry) |
    #   "recovery" (does not)
    retired: bool  # τ

    @property
    def failed(self) -> bool: ...  # outcome is not None — the FAILED view
    def __await__(self) -> Generator[Any, None, Fiber]: ...
    def retire(self) -> None: ...  # O-Retire
```

| Member | Contract |
|---|---|
| construction | Definition 49's fresh tuple `⟨d, p, e, π, ∅, ⊥, Inactive⟩`. Algorithm 4 does not spell the initialization out, but `refresh`'s Line 3 comparison is only correct if a fresh fiber's `target` is already the ⊥ sentinel: `state=INACTIVE`, `target=NoTarget`, `committed=None`, `dispose=Accumulator()` (chain `EMPTY`, `epoch` 0), `inertia=None`, `outcome=None`, `origin="none"`, `retired=False`. |
| `Fiber.__await__` | Algorithm 5 Line 25's `f.await()`. **It loops until no transition is in flight** — `inertia is None` *and* the state is settled (INACTIVE or ACTIVE) — rather than awaiting the handle it first saw. A dependent that chains unload→reload *replaces* `fiber.inertia` with a new task (Line 34), so awaiting the captured handle would return while the dependent is mid-reload and let the provider run its inverses underneath it. **Each turn of that loop awaits `asyncio.shield(inertia)`.** Without the shield, cancelling any one waiter cancels the transition *every other waiter is watching*: Line 25's drain awaits every notified dependent, so one cancelled drain would tear down a transition the provider's own teardown depends on. (The present package does exactly this, for exactly this reason — `libs/cordis/src/cordis/runtime.py`, the settle loop.) The Python-native replacement for the TS reference's `Fiber & PromiseLike<Fiber>`. |
| `Fiber.retire` | O-Retire: sets `retired` and calls `refresh`. Unconditional on state (line 1757). **Monotone** — there is deliberately no API that writes it back (Lemma 59(5); §4.4 Configuration, line 2955: Theorem 80 "rests on a fiber an accumulator retires staying retired"). Re-enabling is the loader's revision composite, which builds a **new** `Fiber`. |
| `Fiber.state`, `.committed`, `.target`, `.uid`, `.inject`, `.inertia`, `.dispose` | public by Table 2, so cordis's own tests reach them without touching a `_name` (`under-exposed-access` binds the tests too). |

#### 1.10c `cordis.registry` — `Runtime` (Algorithms 3 and 5, the one store, the barrier)

```python
class Runtime:
    """The registry and the one mutable store. dom(F_γ) is enumerated through ctx.registry.
    Implements HostLike."""

    def __init__(self) -> None: ...
    @property
    def root(self) -> Context: ...
    def instantiate(self, on: ContextLike, spec: Instantiation, /) -> Fiber: ...
    def remove(self, fiber: FiberLike, /) -> None: ...  # O-Remove
    def rewrite_context(self, ctx: ContextLike, /, **tables: Any) -> None: ...
    def notify(
        self, ctx: ContextLike, keys: AbstractSet[Key[Any, Any]], test: NotifyTest | None = None, /
    ) -> frozenset[Fiber]: ...
    def refresh(self, fiber: FiberLike, /) -> None: ...
    def divert(self, fiber: FiberLike, target: Target | NoTarget, /) -> None: ...
    async def reload(self, fiber: FiberLike, target: Target, /) -> None: ...
    async def unload(self, fiber: FiberLike, /) -> None: ...
    def spawn[T](self, coro: Coroutine[Any, Any, T], /, *, undoing: bool = False) -> asyncio.Task[T]: ...
    def spawn_transition(self, coro: Coroutine[Any, Any, None], /) -> asyncio.Task[None]: ...
    async def settle(self) -> None: ...
    async def idle(self) -> None: ...
    async def shutdown(self, *, grace: float = 1.0) -> None: ...
```

| Member | Paper construct |
|---|---|
| `Runtime.root` | the root `Context`, whose `fiber` is the root marker of Algorithm 6 Line 6. **Two things U13 must get right, both found at the wave-4 integration and neither obvious from this line.** (1) **The marker is built with no parent and its state must be `ACTIVE`.** `Fiber.parent` is `ContextLike \| None` because a root fiber whose parent context is its own cannot be built in any order (§1.10b), so the marker is `Fiber(uid=…, inject=frozendict(), provide=frozenset(), name="<root>", parent=None)`, then the root `Context` is built around it, then `marker.ctx = root_ctx`. `Context._frames` reads the absent parent as the end of Algorithm 6's walk, so no root predicate is needed on either protocol. (2) `Fiber.__init__` writes `INACTIVE`, and OD-7 refuses `effect`, `set` and `use` on an `INACTIVE` or `UNLOADING` fiber — so the bootstrap's first `root.use(...)`, which §2.4 licenses explicitly ("from inside a running iteration **or the bootstrap**"), would raise `DeadContext` against a freshly built marker. `Runtime.root` must therefore put the marker in `ACTIVE`, which is the honest tag: the root is loaded by definition and never transitions. **Do not instead exempt a parentless fiber inside `context`'s dead-state test** — that would weaken OD-7 for every root-level effect, and those effects' inverses are what `shutdown` has to run. `..._context.py::test_a_dead_fiber_draws_no_uid_for_a_use[INACTIVE]` and `::test_stale_episode_cannot_install[INACTIVE]` pin the refusal from the other side, so U13 meets this as two red tests rather than a silent bootstrap failure. |
| `Runtime.instantiate` | Algorithm 4 Lines 7–9, the construction half `Context.use` delegates (R-E), **and nothing beyond them: it registers no row**. The only place a `Fiber` is built, so the uid allocator has one caller. It is also where §1.10b's two root-marker facts matter — the marker is the one `Fiber` built with `parent=None`, and it is built here or in `__init__`, not through this member. |
| `Runtime.insert` | **O-Insert's conclusion**: put the row in `F_γ`. Split out of `instantiate` at the wave-4 integration so §2.4's recommended "re-check *then* insert" is writable; see the `HostLike` row in §1.2b for the orphan row the old shape left and why no other close exists. `Context.use`'s effect callback is the only caller. |
| `Runtime.remove` | **O-Remove**, the rule the shell previously had no realization of at all. It enforces the rule's four premises against the live row — `fiber.retired`, `state is INACTIVE`, `decisions.provided(store, uid)` empty, and no registered fiber whose `parent.fiber` is this one — **drops the row from the registry**, which is the whole of Table 2's "the fiber dropped from its runtime, with uid cleared" (§11: the allocator is monotone, so the name goes out of use and no field is written), raising a `CordisError` naming the unmet premise otherwise. Without it a retired INACTIVE fiber is only *vestigial*, and Lemma 62(2) excepts exactly "an O-Insert drawing the name `n` or **claiming a key of `p_n`**" (lines 2176–2177): because `decisions.plan_insert` and `Claim` quantify over `dom(F_γ)` unconditionally on lifecycle state (line 1747), the dead row's provision claim stands forever, so `Loader.revise` — §4.4 Configuration's composite and failure's only exit — HMR's entry swap and `patch_isolation`'s reference path would every one of them raise `ProvisionConflict` for any component with a non-empty provision, and the registry `notify` iterates would grow without bound. `Loader.revise` and `hmr.reload_modules` call it **children before parent**, which is the `∀m. π_m ≠ n` premise and is the order §4.4 Configuration states in so many words ("removes the entry, children before parent as O-Remove requires"). |
| `Runtime.rewrite_context` | the **only** caller of `Context.rewrite` (§1.10a), and the whole reason that mutator is not reachable from `loader.py` directly. Algorithm 7 Lines 6 and 8 and §5.2.1's `metadata` change go through it, so the "loader-only" rule on the one `Context` mutator is enforced by the import graph (`registry → context` is already a concrete edge, `loader → registry` already exists, and nothing is added to §3.1) rather than by a convention in prose. Covered by the Lemma 59 exemption of §2.7, like the writes themselves. |
| `Runtime.notify` | **Algorithm 3**, with the three-argument form Algorithm 7 Line 18 requires. `test` is **constructed here when the caller passes none** — `decisions.realm_test(ctx.realms(keys))`, a closure over the *notifying* context's resolved realm table, which is what Algorithm 3 Line 5 compares against and which no `NotifyTest` can see for itself (§1.7). `ContextLike.realms` is the member that makes this legal: `ctx` arrives as a `ContextLike` and `under-exposed-access` forbids reaching `Context._realms` from here (added at the wave-4 integration, §1.2b). Each `Candidate` is projected with `row.ctx.realms(row.inject.keys())` for the same reason. Iterates the **whole** registry. Returns the fibers it refreshed "so that a caller can wait for them" (line 3140) — it does **not** wait. |
| `Runtime.divert` | **Algorithm 5 Lines 4–11** alone: write the target, then the inertia check and at most one spawn. Factored out because it has **two** callers — `refresh`, which computes the target first, and Algorithm 4's O-Retire closure, which passes ⊥ (§2.4). |
| `Runtime.refresh` / `.reload` / `.unload` | **Algorithm 5.** `refresh` is synchronous (Line 2's `target_view`, then `divert`); `reload` and `unload` are coroutines run as tasks, and `divert` is the only spawn point (footnote 2, lines 3244–3248). §2.5 gives the line-by-line ordering and §2.5a the refinement map against the nine rules. |
| `Runtime.spawn` / `.spawn_transition` | **The one task factory, in two entry points, and the lifecycle must not use `asyncio.TaskGroup`.** `spawn` is generic in the coroutine's result (`engine.arm` spawns `execute`, which returns an exception or `None`) and adds to the owned set; `spawn_transition` is `spawn` **plus the quiescence accounting, both halves of it**: it increments the count, creates the task, and attaches the done-callback that decrements it and discards the task. **No transition body counts anything** — every exit from `reload`/`unload`, cancellations and re-raises included, decrements exactly once because a task runs its done-callback exactly once (§2.5 states the rule and why a hand-written end-call would be wrong on both the leak and the double-decrement side). Two names rather than a flag so **the distinction is visible at every call site**, which is the point: see the quiescence row below. Two reasons, both load-bearing: a transition routinely **outlives the scope that spawned it** (a `notify` from inside one fiber's step spawns another fiber's transition, which the first fiber's `async with` would then wait on or cancel), and a `TaskGroup` **cancels its siblings when one child raises**, which §4.4 forbids outright — "the failure likewise stays on the fiber rather than propagating to its parent, leaving siblings running" (lines 2911–2912). `spawn` instead adds to an **owned task set** and discards on completion (`task.add_done_callback(self._owned.discard)`), which keeps a strong reference so no transition is garbage-collected mid-flight and gives `shutdown` and `idle` something to enumerate. This is recorded in `libs/cordis/CLAUDE.md` because `TaskGroup` is the first thing a Python reviewer reaches for. |
| `Runtime.settle` / `.idle` / `.shutdown` | **Core, not an extension** — every §4.3 property is stated at a quiescent state, so the suite cannot be written without a barrier and no later unit can supply one. The paper gives `quiet(γ)` (Definition 53 eq. 49) as the predicate and Theorem 73 as the guarantee that it is reached, but no barrier to wait on it, so this is a gap the port must fill rather than an optional add-on. `settle()` is **exact, not polling**: `spawn_transition` is the only thing that moves the count, a shared future resolves when it returns to zero, and a transition that ends by starting another (Lines 22–23, 33–34) is accounted for before the count is re-read — because the chained `spawn_transition` runs **inside** the finishing task, so its begin lands before that task's own done-callback decrements. **The unit of quiescence is the fiber-level transition, and nothing else.** Only `spawn_transition`'s tasks are counted, so `settle()` agrees with `decisions.quiet` *by construction* — `quiet` (eq. 49) reads fiber rows alone and can see no effect task, so any other reading would let `settle()` and `Inspection.quiet()` disagree. The alternatives are both wrong: counting only some lifecycle work makes `settle()` return while an armed effect iterator is mid-iteration and still able to `ctx.set`; counting *every* spawned task means the canonical plugin shape — yield the inverse, then loop until cancelled — never lets `settle()` return at all. **The consequence the test plan must honour** is therefore stated rather than discovered: an armed `ctx.effect` iterator is **not** counted, so store stability after `settle()` is not guaranteed, and a suite that needs it awaits `idle()` as well (§4.2 step 4). `idle()` awaits owned background work — every task in the owned set, transitions and armed effect iterators alike — and **re-raises the first failure**, so a dead task reaches the caller instead of becoming a never-retrieved exception. `shutdown(grace)` retires the root's children, settles, and past the grace period cancels only the transitions of LOADING fibers - **never anything that is reverting** (§11.17). If one hangs, `shutdown` returns with that fiber still UNLOADING and says so, which is an honest report rather than a silent half-teardown. **That cancellation is outside the calculus** — §4.4 line 2893 says "the rules never decline a deactivation" — and is documented as a host escape hatch, which is all that remains of X-1. |
| the uid allocator | an instance field, not a module global (`import-time-side-effects`: `itertools.count` is in the gate's `extra-impure` list and cordis's budget there is zero) |

### 1.11 `cordis.composition` — entries and reconciliation, pure (§5.2.1, Definition 81)

A public path under the root gate, so this is what an operator imports.

| Name | Signature | Paper construct |
|---|---|---|
| `Entry` | `@dataclass(frozen=True, slots=True)` `class Entry:` `id: str`; `url: str`; `isolate: frozendict[str, bool \| str] = frozendict()`; `intercept: frozendict[str, Any] = frozendict()`; `config: Any = None`; `disabled: bool = False` | **Definition 81**, all six fields. `isolate` is **per key** (OD-8): line 3427 — "the `isolate` field selects between two scoping rules per key"; `True` → a local realm tagged by the entry's `id`, a string → a global realm shared by every entry naming it. |
| `Tree` | `@dataclass(frozen=True, slots=True)` `class Tree:` `entries: tuple[Entry, ...]`; `children: frozendict[str, Tree]` | the configuration tree (line 3381) |
| `Change` | `Change = Literal["rebuild","realms","metadata","config","enable","disable"]` | — |
| `reconcile_entry` | `def reconcile_entry(old: Entry, new: Entry, /) -> tuple[Change, ...]` | the **five-way per-field dispatch** (lines 3413–3423), in the paper's own order: `id`/`url` → `rebuild`; `isolate` → `realms`; `intercept` → `metadata`; `config` → `config`; `disabled` → `enable`/`disable`. `rebuild` short-circuits the rest. **Every member of `Change` has exactly one named `Loader` member that applies it** (§1.13): `rebuild` → `revise`, `realms` → `patch_isolation`, `metadata` → `apply_metadata`, `config` → `apply_config`, `disable` → `disable`, `enable` → `enable`. A `Change` with no consumer is a branch of the paper's dispatch the port does not implement, which is why the mapping is written out rather than left to a reader to check. |
| `reconcile_children` | `def reconcile_children(old: tuple[Entry, ...], new: tuple[Entry, ...], /) -> tuple[ChildChange, ...]` | the **keyed diff over child ids** a `group` entry's `config` update is (lines 3419–3422): create / remove / update, where update re-enters `reconcile_entry`, so group reconciliation and entry update recurse together. **`ChildChange`'s fields are a wave-1 choice U5 may refine, recorded because the design names the type only inside this signature**: `(kind: "create" \| "remove" \| "update", id, old, new, changes)`, the last field carrying `reconcile_entry`'s own dispatch so the recursion is expressible. |
| `resolve_names` | `def resolve_names(entry: Entry, lookup: Callable[[str], Key[Any, Any] \| None], /) -> tuple[frozendict[Key[Any, Any], bool \| str], frozendict[Key[Any, Any], Any]]` | **the string→`Key` map, specified rather than assumed.** An `Entry` is a record in a configuration file (line 3368's `url` implies one), so its `isolate` and `intercept` fields name keys as **strings**, while Algorithm 7 computes `Δ = {k \| ρ(k) ≠ ρ'(k)}` over actual keys (Line 4, line 3445). The resolution is therefore a named, pure function, it is **total over the entry's named keys**, and it **raises `UnknownKey`** on a name no loaded component declares — otherwise a typo in a configuration file silently reassigns nothing, which is the worst available failure mode. `lookup` is supplied by the loader from the `provide`/`inject` declarations of the components it has loaded (§1.13, `Loader.keys`). |
| `realms_for` | `def realms_for(entry: Entry, keys: AbstractSet[Key[Any, Any]], local: Callable[[str, Key[Any, Any]], Realm], shared: Callable[[str], Realm], /) -> Realms` | the two scoping rules of lines 3427–3431, over the **resolved** `Key` map `resolve_names` returns. It is pure and takes the two factories, so the *lifetime* of a shared realm is not its business: that is the `Loader`'s realm table (§1.13), which implements the rule the same paragraph states and this function cannot — "**A realm is discarded once no entry names it**" (lines 3430–3431). |
| `IsolationPatch` | `@dataclass(frozen=True, slots=True)` `class IsolationPatch:` `delta: frozenset[Key[...]]`; `diff: frozendict[Key[...], RealmMove]` | Algorithm 7 Lines 4–7's decided plan |
| `RealmMove` | `@dataclass(frozen=True, slots=True)` `class RealmMove:` `old: Realm`; `new: Realm`; `entry_tag: object`; `provider_tag: object \| NoProvider` | `(s₁, s₂, d₁, d₂)` of Algorithm 7 Line 7/11 |
| `NoProvider` | `NoProvider = sentinel("NoProvider")` | **`d₂`'s absent value.** Algorithm 7 Line 7 dereferences `store[ρ(k)].fiber.ctx[δ_k]`, but Line 12's own guard (`store[s₁] and not store[s₂]`) shows an **unbound old slot is an expected case** — and then there is no provider to read a tag off at all. Tested with `is`, never in a `match` case (R-D's discipline). |
| `plan_isolation` | `def plan_isolation(realms: Realms, new: Realms, tags: ..., store: Store, fresh: Callable[[], object], /) -> IsolationPatch` | Algorithm 7 Lines 2–7. **`provider_tag` is `NoProvider` whenever the store holds no `Impl` at the old realm**, which is the Line 7 case the printed line leaves undefined. `plan_splice` and `affected` then both read `d₂ = d₁` as **false** — the provider does not satisfy `own` — so Line 12's conjunct fails on `d₁ = d₂` as well as on `store[s₁]` and no binding moves, and Line 17's `(d₂ = d₁)` term is `False` so an own-agreeing dependent is correctly classified as unaffected rather than against a tag that was never read. |
| `plan_splice` | `def plan_splice(patch: IsolationPatch, store: Store, /) -> tuple[Splice, ...]` | Algorithm 7 Lines 10–14: move the binding **exactly when `d₁ = d₂`** (the provider satisfies `own`, eq. 64) and the old slot is occupied while the new one is not. **`Splice`'s fields are a wave-1 choice U5 may refine, recorded for the same reason as `ChildChange`**: `(key, old realm, new realm)` — the decision stays over realms, so the plan is pure and the splice remains one await-free read-modify-write on the live store. |
| `affected` | `def affected(patch: IsolationPatch, /) -> NotifyTest` | Algorithm 7 Lines 15–17: `candidate.realms[k] ∈ {s₁, s₂} and (candidate.tags[k] == d₁) != (d₂ == d₁)` — the `own`-separation test of lines 3473–3477, returned as a `NotifyTest` (declared in `model`) so it drops straight into `Runtime.notify`'s `test` parameter with no adapter. **It carries no `key ∈ candidate.inject` conjunct, and must not grow one:** Line 18 substitutes it "in place of **the realm test** of Algorithm 3", and the declaration test is `decisions.candidates`' own (§1.7, corrected at wave 2), so adding it here would apply it twice on one path and leave it missing from neither. |
| `format_tree` / `parse_tree` | `def format_tree(tree: Tree, /) -> str` / `def parse_tree(text: str, /) -> Tree` | pure serialization; the file I/O half is `loader.read_tree` |
| `tree_from_data` | `def tree_from_data(data: object, /) -> Tree` | **a `Tree` from already-parsed data: the one reader, with every field check on it** (public at the wave-6 integration; `parse_tree` is this applied to `json.loads(text)`). It exists because `loader.include` takes its parser by injection — §5.2.1's YAML, which cordis does not vendor — and with no such entry point that parser's result had to be round-tripped back through `json.dumps` to reach `parse_tree`. That cost a serialization, and, the reason this is a fix rather than a tidy-up, it refused a payload JSON has no spelling for (a date, a non-`str` key — `Entry.config` is `Any` by Definition 81) with a `TypeError` from an encoder the host never asked for instead of with this reader's own field message. |

`group` and `include` live in `loader.py`, not here: both call `ctx.use` (line 3386 — "ordinary
components resting on the instantiation primitive of Definition 52"), which would make
`composition.py` impure and would split one file across two work units. `composition.py` stays
pure and importable by `modules.py`.

### 1.12 `cordis.modules` — HMR's pure half (Algorithms 8 and 9)

| Name | Signature | Paper construct |
|---|---|---|
| `Imports` | `type Imports = Callable[[str], frozenset[str]]` | `get_imports(url)` — "the modules that `url` **directly imports**" (line 3493). **Forward edges only**, never importers. |
| `Classification` | `@dataclass(frozen=True, slots=True)` `class Classification:` `accepted: frozenset[str]`; `declined: frozenset[str]` | Algorithm 8's return |
| `classify_modules` | `def classify_modules(stashed: frozenset[str], externals: frozenset[str], imports: Imports, /) -> Classification` | **Algorithm 8**, reproduced as written, including Line 19's `else` branch that grows `pending` **without** setting `progress ← true` and Line 21's "anything still undecided, caught in an import cycle, defaults to declined" (line 3527). Iterates a snapshot of `pending` per pass, since Lines 12/16/19 mutate it, **in ascending name order** — settled at wave 2, and load-bearing, not cosmetic. Line 9's order is *observable in `declined`*: a frontier url tested before a sibling that would have decided it falls to Line 19 instead, whose frontier growth Line 21 then declines, and `declined` is Phase 2's traversal boundary, so the stale set moves with it. The paper iterates a mathematical set and admits every order; over a Python `set` of strings the order is seeded per process, so an unsorted loop is a function that is not pure in its arguments. On the probe graph in `modules.py`'s docstring 115 of the 120 orderings answer `declined = {ghost}` and 5 answer `{}`. `sorted` picks one deliberately; it is determinism, not a better fixpoint (OD-9 option (b) is the better fixpoint, and taking it would make this order immaterial). See OD-9. |
| `dependencies` | `def dependencies(root: str, declined: frozenset[str], imports: Imports, /) -> frozenset[str]` | **Algorithm 9 Lines 1–8.** Forward reachability that **stops at** `declined` (Line 4), cycle-safe through the visited set. |
| `detect_stale` | `def detect_stale(entries: Sequence[Entry], accepted: frozenset[str], declined: frozenset[str], imports: Imports, /) -> tuple[frozenset[str], tuple[Entry, ...]]` | **Algorithm 9 Lines 9–16, iterated to a fixpoint**: run the whole pass over `entries`, union every stale entry's tree into `accepted`, and repeat until a pass adds no new stale entry. Returns the grown `accepted` (the invalidation set Phase 3 evicts) and the stale entries in entry order. This keeps Line 14's cascade — which lines 3551–3552 state is its purpose, "that tree is then folded into `accepted`, so every stale module along it is invalidated in the next phase" — while removing the literal in/out mutation's dependence on enumeration order. See OD-10. |
| `ReloadPlan` | `@dataclass(frozen=True, slots=True)` `class ReloadPlan:` `evict: frozenset[str]`; `parents: frozendict[str, str]`; `swap: tuple[Entry, ...]`; `refresh_finder: bool`; `keep: frozenset[str]`; `restart: frozenset[str]` (§13.2) | Algorithm 10's plan, **declared here rather than only appearing in a signature** (U1 writes it in full, so U6 can write `plan_module_reload`'s return type and U18 `invalidate_caches`'s argument without asking what the fields are). `evict` is every `sys.modules` name to delete, already expanded over dotted prefixes; `parents` maps each evicted dotted name to its **parent dotted name** — the declared type is `frozendict[str, str]`, and the leaf an earlier draft of this row described as a second tuple member is `name.rpartition(".")[2]`, recoverable with no field (confirmed at wave 2 against U1's shipped declaration, which three units annotate against). A name is listed only when its parent is **itself in `loaded`**: with no parent object in `sys.modules` there is no attribute for `invalidate_caches` to clear. `swap` is the stale entries in entry order. `refresh_finder` answers only the **"a file appeared"** half of its trigger, as `accepted - loaded` — a name classified accepted that was never a `sys.modules` key (settled at wave 2). Nothing in `(accepted, stale, loaded)` carries filesystem state, so a **vanished** file is not derivable here and stays with whatever drives the watcher, beside the batch-formation question §2.7 already leaves there. It remains the one case `importlib.invalidate_caches()` is needed for. |
| `plan_module_reload` | `def plan_module_reload(accepted: frozenset[str], stale: Sequence[Entry], loaded: AbstractSet[str], /, *, declined: frozenset[str] = frozenset()) -> ReloadPlan` | Algorithm 10's decision half: which module names to evict (expanded over dotted prefixes, `declined` ones left out by `evicts`, §13.2, against `loaded`, the live `sys.modules` key set handed in as a value so the function stays pure), which parent attributes to clear, which entries to swap |

Phase 1's real product is `declined`, the traversal boundary Phase 2 needs. In an **acyclic**
import graph `accepted == stashed` exactly: `pending` is seeded with the *dependencies* of the
stashed files (Lines 5–6), so the walk goes away from the change, and Line 10's test
(`get_imports(url) ∩ accepted ≠ ∅`) can only fire on a module that imports a stashed file, which
downward of a stashed file requires a cycle. Upward propagation is Phase 2's entry-rooted forward
walk, which is the correct direction because import edges run importer → imported. Do not "fix"
`get_imports` into a reverse-edge lookup: it would change Algorithm 8's fixpoint and its
cycle-default.

### 1.13 `cordis.loader` — the shell for entries and managed realms

A public path under the root gate.

| Name | Signature | Paper construct |
|---|---|---|
| `Loader` | `class Loader:` `def __init__(self, ctx: Context, *, resolver: Resolver) -> None` | the loader fiber; holds the entry↔fiber binding **both ways** (line 3362) |
| `group` | `group: Component[tuple[Entry, ...]]` | `@cordisjs/group` — a list of child entries loaded as a subgroup (line 3384). Its `apply` calls `ctx.use` per child and re-enters `composition.reconcile_children` on a config update. |
| `include` | `include: Component[IncludeConfig]` | `@cordisjs/include` — an external configuration grafted in as a nested subtree (line 3385). §5.2.1 says "YAML or JSON"; **cordis stays standard-library-only, so `include` parses JSON and takes its parser by injection**: `IncludeConfig` carries `parse`, defaulting to `json.loads`, and a host that wants YAML supplies `yaml.safe_load`. No YAML dependency enters `pyproject.toml`; the capability is not lost, only un-vendored. |
| `IncludeConfig` | `@dataclass(frozen=True, slots=True)` `class IncludeConfig:` `path: Path \| None = None`; `url: str \| None = None`; `parse: Callable[[str], Any] \| None = None` | `include`'s payload, **declared rather than only named in a signature** (U1 writes it in full). Exactly one of `path`/`url` is set; `parse is None` means `json.loads`. |
| `_LOADER` | `_LOADER: Key[Loader]`, published by one internal service component the loader instantiates lazily | **the channel from `group`/`include` to the `Loader`, which this table named nowhere** (added at the wave-6 integration). Both are ordinary module-level `Component`s whose `apply` takes `(ctx, config)`, while loading a child entry needs the `Resolver`, the `keys` index and the realm table — all the loader's — so the loader publishes itself at this key through one internal service component (an ordinary `ctx.set`) and the two declare it in their `inject`. That is the paper's own shape for them ("ordinary components resting on the instantiation primitive", line 3387), and it buys the load order for free: a `group` fiber cannot run its `apply` until `_LOADER` is committed, because that is what L-Begin means. **It stays private and a host may not inject it**, which is the settled call rather than an omission: the loader's record table is coupled to the fiber lifecycle only at the paths the loader itself drives (a group's reload drops its children's records before re-grafting), so a component that grafted entries of its own through an injected loader could reach a re-graft against a record table still holding those ids. A public key would therefore need that coupling made total first. One consequence to know rather than rediscover: because the channel is `ctx[_LOADER]`, every hook on these two components is unusable on a non-ACTIVE fiber, which is why `apply_config` gates the `update` hook on `FiberState.ACTIVE`. A composition holding a `group` or an `include` therefore carries **one extra registry row**, the `cordis:loader` service fiber, which realizes no entry and is never retired — `entry_of` answers `None` for it, and the invariants suite and `explain()` both see it. |
| `Loader.keys` | `@property def keys(self) -> Mapping[str, Key[Any, Any]]` | the name→`Key` index `composition.resolve_names` is given, built from the `inject`/`provide` declarations of every component the loader has loaded. A name it does not hold is an `UnknownKey`. |
| `Loader.apply` | `async def apply(self, tree: Tree, /) -> None` | reconciles to `tree` by issuing instantiations and retirements, concurrently (line 3410: "the loader loads modules concurrently, where bringing up a large configuration spends its time" — Theorem 70 means there is no load order to arrange). **Not transactional**: §5.2.1 claims only Theorem 80's endpoint; only HMR's Algorithm 10 is stated transactional. **That is a statement about the loader's own tables too**, which reads as being about fibers alone (spelled out at the wave-6 integration). The applied-tree record is therefore advanced against **what the round did** and not against the plan, whether it raised or not (`composition.applied_after`, §11): the earlier reading — "a mid-round raise leaves the applied-tree record un-advanced, so the next round re-diffs from the previous tree" — is **false and was not benign**, because that re-diff was unrecoverable through `apply` in both directions (a survivor of a half-done create round was refused as a duplicate id for ever while a tree naming nothing issued nothing and returned, and an entry whose revision dropped its record was dispatched against a record that was not there, in silence, for ever). Each phase is gathered with `return_exceptions=True` and the first failure re-raised afterwards, so the round has stopped moving before that record is computed over it — **which holds for a raise and not for a cancellation**, where the gather re-raises with its siblings possibly still running, so the record is computed over a round in flight. That is why the record is per **applied value** rather than per entry id (§11.8): the next `apply` of the same tree re-diffs the edit an interrupted arm never made, and a cancelled round is otherwise not rolled back at all — the sentence `hmr` states for Algorithm 10 (§1.14(3)), owed here too. A shared `Realm` minted for an entry whose `use` then raised holds no claim (the *claim* is taken only after a successful `use`) and is discarded at the next count-out (§11.9). |
| `Loader.apply_metadata` | `def apply_metadata(self, entry: Entry, intercepts: Intercepts, /) -> None` | **§5.2.1's `metadata` change** (line 3415: "updated in place, as interception metadata is consulted at read time and needs no reload"). One call to `runtime.rewrite_context(entry.ctx, intercepts=...)`, synchronous, no transition, no `notify` — which is the paper's own claim about it, and which is realizable only because the intercept table resolves through the parent chain (§1.4): a derived context would not be the one the entry's children already hold. The write is the entry's own `ν`; it is merged onto the enclosing entries' at each read, so every descendant sees it, one that intercepted the same key included (§11.23). |
| `Loader.apply_config` | `async def apply_config(self, entry: Entry, config: Any, /) -> None` | **§5.2.1's `config` change** (lines 3417–3418), which had no delivery path at all while `bind_config` folded the payload in at `ctx.use` and `fiber.apply` never re-read it. The loader owns **one `ConfigCell` per entry** (§1.5), which `Instantiation.apply_for` closes over — the cell is built in `_instantiate` for a component declaring an `update` hook and handed to `Context.use(component, cell=cell)`, which is the keyword §1.10a gained at the wave-6 integration precisely so this sentence has a realization; a component declaring no hook gets no cell and `bind_config`. `apply_config` writes the new payload into that cell and calls the component's declared `update(ctx, old, new)` hook. `True` ("I applied it") ends there — line 3418's "reloading only on a material change". `False`, or **no declared hook at all**, falls back to `self.revise(entry)`, which is §4.4 Configuration's composite and the calculus's own answer. So a component that declares nothing gets the paper's semantics with no deviation, and one that declares a hook gets line 3418's behaviour under the named Lemma 59(5) exemption §1.5 records — the same shape as Algorithm 7's exemption, and tested the same way, at its endpoint. `group`'s own `update` is what makes §1.13's "re-enters `reconcile_children` on a config update" true: `group.apply` holds the cell, and the hook runs `composition.reconcile_children` over the old and new child lists. |
| `Loader.disable` / `.enable` | `async def disable(self, entry: Entry, /) -> None` / `async def enable(self, entry: Entry, /) -> None` | **§5.2.1's `disabled` change** (line 3423: "unloads the fiber when set and reloads it when cleared"). `disable` is `fiber.retire()` and nothing else — §4.4 Configuration states it outright, "disabling is an O-Retire" — then an `await fiber` so the caller sees the deactivation finished. `enable` is `revise`, **not** an un-retire: lines 2955–2957 give the two reasons a rule writing `τ` back to ⊥ is refused (Theorem 80 rests on a retired fiber staying retired, Lemma 59(5); and Definition 53 reads no parent pointer, so an un-retired fiber "would activate with its creator gone"), and the paper's own implementation note is that "re-enabling an entry instantiates a fresh fiber, the entry being the identity that survives revision". **One consequence of "`retire()` and nothing else", left as the paper states it** (wave-6 integration): the row stays in the registry, retired and un-removed — Lemma 62(2)'s vestigial entry — and holds its provision claim until `enable`'s revision removes it. So a round that disables entry A and creates entry B providing the same key at the same realm raises `ProvisionConflict`. An O-Remove in `disable` is the obvious "fix" and is refused twice over: it is a second rule in a dispatch the paper gives one, and it would make `fiber_of` answer a fiber the registry no longer holds. |
| `Loader.realms` | `@property def realms(self) -> Mapping[str, Realm]`, with a per-name reference count over the entries naming it | **the rule `realms_for` cannot implement: "A realm is discarded once no entry names it"** (lines 3430–3431). The loader keys shared realms by the string an entry's `isolate` names and counts the entries naming each one; a local realm (`isolate: true`) is keyed by `(entry.id, key)` and released with the entry. When a count reaches zero the `Realm` is dropped from the table **after asserting its store slot is empty** — which it must be, the provider's own deactivation having emptied it (Corollary 69) — so neither the `Realm` atom nor whatever the store held at it is retained for the process's life. `test_shared_realm_is_reclaimed` names it. |
| `Loader.fiber_of` / `.entry_of` | `def fiber_of(self, entry_id: str, /) -> Fiber \| None` / `def entry_of(self, uid: Uid, /) -> Entry \| None` | **line 3362's binding, made readable** (added at the wave-6 integration). "Holds the entry↔fiber binding both ways" is unreadable as this table first stated it: the binding is the loader's private record map and `under-exposed-access` forbids every reader outside `loader.py`, cordis's own tests included. These two are that pair of lookups, each total (`None` for an id this loader does not hold, or a fiber no entry declares — the `_LOADER` service row, and any fiber a component instantiated itself). `entry_of` is also what line 3362's other direction needs: "a component that revises its own configuration or disables itself has the change written back to its entry". |
| `Loader.release_realm` | `def release_realm(self, name: str, /) -> None` | the hand-hold on "a realm is discarded once no entry names it" (lines 3430–3431), **listed here at the wave-6 integration**: the member shipped at wave 6 and §3.2's purity budget already named it, while this table described only the rule. It drops a shared realm whose reference count has reached zero **after asserting its store slot is empty** (Corollary 69) and refuses a realm an entry still names, naming it. |
| `Loader.patch_isolation` | `async def patch_isolation(self, entry: Entry, realms: Realms, /) -> None` | **Algorithm 7's shell**: plan → write the per-key tags (Line 6) → re-plan → write `ρ'` (Line 8) → drive the entry's transition → splice → one batched `notify(ctx, Δ, affected)`. All tags and diffs for every `k ∈ Δ` are computed **before** the realm table is swapped and the transition driven; the splice and the single `notify` happen **after**. The two planning passes are not optional and are not an optimisation: `plan_isolation` is pure and cannot perform Line 6, whose write is what Line 7's provider read compares against (§2.7). The splices are applied as **one** read-modify-write, skipping a move whose destination an earlier splice of the same batch has filled (§2.7). One transition and one notification round per reassignment, however many keys moved. **It is a shorter route, not the semantics** — see §2.7 and OD-12 — so it is exempt from the per-step Lemma 59 check and tested at its endpoint against `revise`. |
| `Loader.revise` | `async def revise(self, entry: Entry, /) -> None` | §4.4 Configuration's **composite, and the semantics of every revision including a realm change**: `fiber.retire()` → `await fiber` so the lifecycle rules deactivate it → **`runtime.remove(fiber)` for the entry's own fibers, children before parent** → reinsert at the same entry id with a **fresh** `Fiber` and possibly a reissued name. The removal step is a real call to a real member (§1.10c), not prose: without it the retired row keeps its provision claim, `plan_insert` refuses the reinsertion with `ProvisionConflict` (Lemma 62(2), lines 2176–2177), and this composite — failure's only exit — could never complete for any component that provides a key. "Children before parent" is O-Remove's `∀m. π_m ≠ n` premise and the order the paper states in words. There is deliberately no shorter path in the calculus and no un-retire (lines 2955–2957). Because a failed fiber's `θ` is `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` (**R-G**), this composite is reachable for a failed entry, which §4.4 (line 2912) makes failure's only exit. **One accepted cost** (wave-6 integration): each revision arms a fresh `ctx.use` on the loader's own context and the previous one is never disposed, so the root marker's accumulator grows by one no-op inverse per revision — `divert` on an already-⊥ retired fiber decides `"none"` — which is growth of a list, not a leaked effect, and is not engineered around. **Superseded by §11.1 for this path:** `revise`'s own `runtime.remove` now drops the entry the retired fiber was instantiated by, so a revision releases the row it replaces and the marker's accumulator does not grow per revision (`..._loader.py::test_revision_cycles_release_the_rows_they_remove`). |
| `Loader.swap` | `async def swap(self, entries: Sequence[Entry], restore: Callable[[], None], /) -> None` | **Algorithm 10 Lines 3-12** (§1.14, §11.29): gives each entry with a fiber in service a fresh one on the context the old one was instantiated on; on a raise runs `restore()` and rebuilds every one of them, then re-raises with any rebuild's failure chained as a `RecoveryFailed`. |
| `Resolver` | `class Resolver(Protocol):` `def load(self, url: str) -> Component[Any]`; `def imports(self, url: str) -> frozenset[str]` | the `url` → component mapping (Definition 81) and `get_imports`. A Protocol because it is a stateful capability with one real driver (`importlib`) and a fake in tests, which is the repository's stated test for a Protocol seam. |
| `read_tree` | `def read_tree(path: Path, /) -> Tree` | file I/O; the pure half is `composition.parse_tree` |
| `boot` | `async def boot(tree: Tree, *, resolver: Resolver) -> Booted` | brings a runtime up from a configuration |
| `Booted` | `@dataclass(frozen=True, slots=True)` `class Booted:` `runtime: Runtime`; `loader: Loader` | — |

**`group`, `include` and `hmr` live inside `libs/cordis` as a deliberate, scoped deviation.** The
paper treats all three as ordinary components *outside* the core — `@cordisjs/group`,
`@cordisjs/include` (lines 3384–3386) and `@cordisjs/hmr` (line 3490: "an ordinary component with no
privileged hook") — which this repository would express as three workspace members under
`plugin-layering`. The owner's scope for this phase is `libs/cordis` only and splitting a package is
a workspace change, so they ship here, each importing nothing the core does not already expose
publicly, which makes lifting them out later a file move. The one thing that cannot ship is a
third-party parser: see `include` above. Recorded as OD-11.

**Nine readings this table left open, settled at the wave-6 integration**, so a later unit reads the
decision rather than re-deriving it. (1)–(8) are each pinned by a named test in
`tests/test_cordis_loader.py`; **(9) is not, and cannot be — no behavioural test distinguishes it
today**, which is the reason it is recorded rather than changed:

1. **`apply` applies every release of a claim before anything new claims, and awaits them** (first
   the removals, widened to every release by §11.26). Line 3410 says only
   "concurrently", which is honoured *within* each phase. A configuration that moves a provision
   from one entry id to another releases and claims one `(key, realm)` pair. O-Insert's premise is
   read over the whole registry including a retired row not yet removed (Lemma 62(2)), and a slot
   holds one binding until the inverse that installed it has run, so issuing them together raises
   `ProvisionConflict`, or fails the newcomer for good with `AlreadyProvided`, for a
   reconciliation Theorem 80's endpoint argument says is fine.
2. **`Tree.children` is a record-level grouping, not a group's child list.** A `group` entry carries
   its children in its own `config` (line 3419) and `include` grafts its subtree on its own fiber,
   so the loader reconciles each tree path's entry list against the same path's previous one and an
   entry moved between paths is one removal plus one creation (which (1) makes work in one round).
   **Entry ids are not namespaced by the path** — `realms_for` tags a local realm by `entry.id`,
   "which the entry carries with it wherever it moves" — so an id must be unique across the whole
   configuration and `_instantiate` refuses a duplicate, saying why.
3. **`group.update` applies the keyed diff where the group stands** (§13.1): it creates a child,
   re-creates one the round has already retracted, and updates the `intercept` and `config` of one
   it holds. `Update` is synchronous, and *removing* a row needs an await (O-Remove's premise is
   `θ_n = Inactive`), so what needs one is retracted by `apply`'s first phase. A removal or a
   reassignment the hook finds still in service, which is `apply_config` called directly, and a
   child's hook that declines, fall back to a `revise` of the whole group.
4. **A `disabled` entry has no record and no fiber at all** (`apply` removes the row, §11.26; a
   direct `disable` keeps it until a round), is reached through `enable` (which
   therefore cannot start from a retirement and instantiates directly), and removing it again is a
   no-op rather than an error — the one place a reconciliation may name an id the loader does not
   hold. A `rebuild` that *also* sets `disabled` stops after the retirement (`reconcile_entry`
   short-circuits a `url` change to `("rebuild",)` alone, so the flag arrives on that path).
5. **`patch_isolation` returns without a transition when `Δ = ∅`.** `isolate` is per key with three
   selectors (OD-8) and only two name a realm, so `{"db": false}` → `{}` is a `realms` change by
   `reconcile_entry`'s field comparison and no change at all by Algorithm 7's `Δ`. This is a
   narrowing of §2.7's "awaits exactly once", not a contradiction: Lines 6–14 are a loop over `Δ`.
6. **A component's `update` hook is consulted only on an ACTIVE fiber**; a non-ACTIVE entry takes
   the revision composite directly. §4.4 line 2912 makes `revise` a failed entry's only exit, and
   the hook's own channel to the loader is `ctx[_LOADER]`, which `InactiveAccess` refuses on a
   fiber with no committed episode — so without the gate a group whose config was a bad shape could
   never be repaired by editing the configuration.
7. **A local realm's `Realm` atom is re-minted when an entry moves between groups** (a move is a
   removal plus a creation, and a local realm is released with its entry), and **only** then: an
   ordinary reassignment that keeps a key local keeps the atom, which is what the release-the-
   difference rule in `_release_realms` is for. Nothing can observe the re-minting — a local realm
   is private to one entry by construction — but the paper's "carries it with it" reads as atom
   identity, so it is written down.
8. **Every component of a round is loaded and indexed before any entry resolves a name.**
   `resolve_names` is total and raises `UnknownKey`, so a child isolating a key only a later
   sibling declares must not fail on list order: a graft is two passes (index all, then
   instantiate all), and `Resolver.load` is called **once** per url per instantiation — the already
   indexed `Component` is carried across rather than re-resolved, because a resolver is a lookup
   this module may not assume is memoized, and never cached between calls, because HMR's whole
   mechanism is that a `revise` after a module reload resolves the url afresh.
9. **`patch_isolation` plans `Δ` against the inherited table**:
   `{k: realms.get(k, inherited[k]) for k in named}` with `inherited = record.on.realms(named)`, so
   a key an entry stops isolating under an isolating ancestor moves to the ancestor's realm and not
   to `key.own_realm`. `apply` never reaches that shape (an entry it instantiates sits on the
   loader's own context, and a group child's `realms` change routes through (3) to a revision); a
   direct call can, and `..._loader.py::test_patch_isolation_equals_revision_for_an_inherited_realm`
   holds it to the revision's endpoint.

### 1.14 `cordis.hmr` — Algorithm 10's shell (§5.2.2)

Per §5.2.2 line 3490 the HMR engine is **an ordinary component** (`@cordisjs/hmr`), not core: it
uses `ctx.use`, the retire path and loader entries with no privileged hook. It ships inside
`libs/cordis` for this phase (OD-11) and depends on nothing the core does not already expose.

**`hmr` ships as a declaration and the host drives the three phases** (settled at the wave-7
integration; this paragraph resolves a direct conflict between the sentence above and §1.13, which
both units of that wave reported independently). "It uses `ctx.use`, the retire path and loader
entries" needs a channel from `hmr`'s own `apply` to a `Loader`, and there is none: `group` and
`include` reach one through `loader._LOADER`, which §1.13 rules private and forbids a host to
inject, and `HmrConfig`'s three fields carry no loader either. Three readings were available —
publish `_LOADER` as a public `Key[Loader]` (which §1.13 argues against, and for reasons that are
about the loader's record table rather than about HMR), give `HmrConfig` a loader or driver field,
or take the paper's "no privileged hook" literally — and the third is the one taken, because it
needs no change outside `hmr.py` and because §2.7 already puts batch formation with whatever owns
the watcher. So `hmr.apply` installs no effect and drives no phase; the phases are
`modules.classify_modules` → `modules.detect_stale` → `modules.plan_module_reload` →
`hmr.reload_modules`, called by the watcher's owner, which is also what must serialize them (see
the transaction row). If a later phase wants the engine self-driving, that is an OD-11-sized
decision about `_LOADER`, not a change to this module.

| Name | Signature | Paper construct |
|---|---|---|
| `hmr` | `hmr: Component[HmrConfig]` | `@cordisjs/hmr`. **Built as `Component(apply=_hmr_apply, …)` with a module-level private function, never with `@component`** (corrected at the wave-7 integration; an earlier draft of this section and U1's stub docstring both said otherwise). §3.1's `hmr` row carries no `authoring` entry, so importing the decorator is an `import-boundaries` finding — the same class of error §1.14 records U1 hitting with `Context` against `ContextLike` — and `loader.py` builds `group`/`include` the same way for the same reason. The row carries no `effects` either, so `_hmr_apply` cannot be annotated `-> Effect` and answers `None` by implicit return, which is Definition 19's degenerate embedding: the fiber installs nothing, so its retirement withdraws nothing. |
| `HmrConfig` | `@dataclass(frozen=True, slots=True)` `class HmrConfig:` `roots: tuple[Path, ...] = ()`; `externals: frozenset[str] = frozenset()`; `debounce_ms: int = 100` | `hmr`'s payload, **declared rather than only named in a signature** (U1 writes it in full). `roots` are the trees the watcher observes; `externals` is Algorithm 8's `externals` input (modules never reloaded); `debounce_ms` is how a batch of watcher events is formed, which §2.7 notes is outside Algorithms 8–10. |
| `Backup` | `@dataclass(frozen=True, slots=True)` `class Backup:` `modules: frozendict[str, ModuleType]`; `parents: frozendict[str, tuple[ModuleType, str, object]]`; `kept: frozendict[str, ModuleType]` (§13.2) | Algorithm 10's rollback record, **declared rather than only named in a signature**. `modules` is every evicted `sys.modules` entry by name; `parents` is what each loaded parent package bound under an evicted submodule's leaf name, as `(parent module, leaf name, bound)` (§11.30), because restoring the `sys.modules` key alone leaves the parent's attribute dangling. **Two fields, footnote 3's host-specific record and nothing else: the third field this row used to specify — `entries: frozendict[str, Component[Any]]`, "each stale entry's pre-call component object" — is gone** (corrected at the wave-7 integration). It was unreachable from everything that could build a `Backup`: `invalidate_caches` is handed a `ReloadPlan` alone, `Loader` publishes no reader for the component an entry resolved to, and `_instantiate`'s component parameter is private — so it shipped as a permanently empty `frozendict`, a field whose type promised components and whose value never held one. What rebuilds an entry is the route line 3578's own sentence names: `backup[entry.url]` is "the previous component **whose cache was just restored**", and in this port `Resolver.load` *is* `import(entry.url)` (§1.13(8)), so `restore_caches` putting the pre-call module objects back is what makes the re-resolution that follows hand the pre-call component out of them. The paper carries the map to avoid a second import; here the second import is a `sys.modules` hit on the object `restore_caches` just wrote. **What the map would have bought, recorded as the owner's call:** independence from that, for a `Resolver` that resolved a url without consulting `sys.modules` and so would read the *new* file on disk and "roll back" to the new component. Such a resolver is outside what Algorithm 10 is written against — the whole mechanism is evict-then-import — and buying the belt costs two new public `Loader` members (a reader for an entry's resolved component, and an instantiation from a held one on the context the entry was instantiated on). (The other half, instantiating on the context the entry was instantiated on, is `Loader.swap`'s, §11.29.) |
| `reload_modules` | `async def reload_modules(ctx: ContextLike, plan: ReloadPlan, entries: Sequence[Entry], loader: Loader, /) -> None` | **Algorithm 10.** Lines 2 and 8 are here and Lines 3-12 are `Loader.swap` (§11.29); between Lines 2 and 3 a submodule whose package binds something else over it is imported again (§11.30), and an evicted package is imported around a declined submodule (§13.2). `ctx` is annotated `ContextLike`, not `Context` (corrected at wave 1): §3.1's `hmr` row has no `context`, and naming the concrete class was a real `import-boundaries` finding on U1's first gate run.  Named apart from `Runtime.reload` on purpose: the paper reuses `reload` for two unrelated things (Algorithm 5's per-fiber transition and Algorithm 10's engine-level transaction). **Two of the four parameters are read by nothing, and the signature is kept anyway** (wave-7 integration). `ctx` is Algorithm 10 Line 1's own parameter, and the `ctx.use` of Lines 6 and 11 is the loader's for the reason the transaction row gives; `entries` is the paper's `stale_entries`, which `plan.swap` already is, in entry order, and which is what Lines 4 and 9 iterate. The honest narrower shape is `async def reload_modules(plan: ReloadPlan, loader: Loader, /) -> None`; it is not taken because this table fixes the signature, the paper's arity is the one a reader checks against, and churning a public signature for tidiness is not worth the edit to a passing suite. |
| `invalidate_caches` | `def invalidate_caches(plan: ReloadPlan, /) -> Backup` | Algorithm 10 Line 2, footnote 3's host-specific half. On CPython, **in this order** (settled at wave 2): first `delattr` the leaf from every `plan.parents` entry that holds the submodule itself (anything else there is the parent's own binding, §11.30), *then* delete each `sys.modules[name]` **and every name sharing it as a dotted prefix**. The order matters because a named parent may itself be in `plan.evict` — an accepted package together with an accepted submodule of it, which `test_plan_module_reload_accepts_a_submodule_without_its_package` pins — so clearing attributes after the deletions would reach for a module object that is no longer there. (Reaching it through `Backup.modules` instead would work and is the same number of lines; attributes-first needs no second lookup.) Deleting the `sys.modules` key alone is not enough either way (import binds a submodule as a parent attribute, so deleting the `sys.modules` key alone leaves the stale object reachable); `linecache.checkcache` each backing file, or post-reload tracebacks render pre-edit source. `importlib.invalidate_caches()` only when a file appeared or vanished — which in code is `plan.refresh_finder`, answering the "a file appeared" half; a *vanished* file is not derivable from the pure plan's arguments and is the watcher's to report (§1.12). **Three rulings settled at the wave-7 integration.** (1) The dotted-prefix re-expansion runs against the **live** `sys.modules`, not the `loaded` snapshot `plan_module_reload` was handed, so it reaches a submodule imported since; a name the re-expansion finds that `plan.parents` has no entry for therefore derives its parent by `name.rpartition(".")[0]`, because deleting such a key while leaving the parent's attribute bound is footnote 3's exact failure. (2) **A module whose `__spec__.origin` is `None` is never evicted** and never enters the backup: a namespace package has no file to re-read and no loader to re-run, so evicting it leaves a hole the following `import` fills with a *different* namespace object and backing it up would promise a restore of something that was never replaced. The origin is read off the live module's own `__spec__` rather than through a fresh `importlib.util.find_spec(name)` — the same object `find_spec` returned at import time, obtained without a finder search and without importing a parent package as a side effect of asking. U18's acceptance row states this as "never enters `accepted`", which is unreachable from this function: `accepted` is `classify_modules`' output over the `stashed`/`externals` a watcher supplies, and nothing in `hmr.py` computes either, so "never evicted" is the row's own consequence and the strongest form available here. (3) `restore_caches` puts back **only what `invalidate_caches` removed**, so a new submodule that a successfully-swapped entry's post-edit import pulled in stays in `sys.modules` beside the restored parent. That is the paper's `restore_caches(backup)` read literally, and nothing in Algorithms 8–10 carries the post-swap key set; if it is ever to matter, the honest close is for `reload_modules` to snapshot `frozenset(sys.modules)` before the swap loop and drop the difference on the recovery arm, which is a change to this row rather than a bug in what is written. |
| `restore_caches` | `def restore_caches(backup: Backup, /) -> None` | Algorithm 10 Line 8 — restores the module objects **and** the parent attributes |
| the transaction | | Lines 3–12: on any failure, restore the caches and rebuild **every** entry in `stale_entries` from `backup[entry.url]` — including the ones that already swapped successfully earlier in the loop (line 3578: "undoing the swaps already made"). All-or-nothing over the batch. Each old fiber is **fully awaited** through the retire path and then **removed with `Runtime.remove`, children before parent**, before its replacement is instantiated (§2.8, §1.10c): the replacement is an O-Insert at the same keys, so without the removal Lemma 62(2) leaves the retired row's provision claim standing and the swap raises `ProvisionConflict`. **Lines 3-12 are one `Loader` member, `swap`** (§11.29), under the loader's lock: each step is `_retract` then `_instantiate` on the context the old fiber was instantiated on, forward and back. Lines 6 and 11 are **not** two `ctx.use` calls: `ContextLike` carries no `use`, and an instantiation this module made for itself would go stale against line 3362's entry↔fiber binding. **Six further rulings, each settled at the wave-7 integration:** (1) the batch is narrowed once, before the first swap, to the entries with a fiber in service — not `disabled`, held by the loader, not retired, and beneath no other of the batch — and both loops iterate that narrowing, because `detect_stale` filters its caller's entry list against the import graph alone and a rollback that *created* a fiber the call never took down is the opposite of all-or-nothing. (2) The recovery loop is total over the batch and what propagates is the **original** error, with the collected rollback failures chained onto it as a `RecoveryFailed` `__cause__` — Line 12 assumes the rollback cannot fail, and abandoning it at the first raise leaves exactly the half-reloaded state Line 12 exists to report, under an error naming the wrong file; this is §2.9's shape for the same problem one level down. (3) A `BaseException` is not rolled back and the caches are left evicted (§2.9/OD-6: a cancellation is the host's, and a module evicted and never re-imported is read afresh by the next import, which is the state the reload wanted). (4) The soundness of the rollback for a component that **provides a key** rests on §2.4's retirement test: the swap moves on once its replacement's `ctx.use` is *armed*, so a rollback that retires that replacement before its callback has run leaves `_retract` with no row to O-Remove, and a callback that then inserted anyway registered Lemma 62(2)'s vestigial row and blocked the rollback's own reinsertion. `Context.use`'s callback tests `fiber.retired` ahead of O-Insert's premise; without that test this row's all-or-nothing claim is **false** for any such component. (5) A component whose *apply* raises is outside the transaction and cannot be inside it: `_instantiate` succeeds, the record is created, and the fiber fails asynchronously onto `fiber.outcome` (R-G), so the swap never raises — line 3574 scopes the `catch` to import failure ("e.g., due to a syntax error"), which is the paper's own boundary rather than a hole. (6) **Serializing two batches is the driver's**, by decision and not omission: Line 2 runs ahead of the loader's lock, so two concurrent calls would interleave their `sys.modules` mutation and their backups, and §2.7 already puts batch formation with whatever owns the watcher — the same component that must await one call before forming the next. |

`importlib.reload()` is **not** used: it re-executes a module body into its *existing* namespace
object, which gives no fresh component and leaves closures over the old globals. Evict, then
`importlib.import_module`.

### 1.15 `cordis.inspection` — the read-only view

| Name | Signature | Paper construct |
|---|---|---|
| `Inspection` | `class Inspection:` `def __init__(self, runtime: Runtime, /) -> None` | a held view that keeps reading live state — one of the two deliberate class exceptions the repository names |
| `Inspection.fibers` / `.bindings` / `.quiet` / `.explain` | `-> Sequence[FiberInfo]` / `-> Mapping[...]` / `-> bool` / `-> str` | `ctx.registry`, `σ_γ`, `quiet(γ)` (eq. 49), and a rendered tree |
| `FiberInfo.parent` | `parent: Uid \| None` | **Definition 49's `π`, as a ninth field beyond the eight U1's stub shipped** (added at the wave-6 integration; §5's U1 row does not list `FiberInfo` among the dataclasses fixed in full). Table 2 maps `π : 𝔑` to `fiber.parent.fiber.uid`, "the fiber owning the context it was instantiated on", so this is the paper's own field rather than a convenience for the renderer — and `explain()` cannot render "a rendered tree" without it. The root marker projects to `None`: it is not a registry row, so no projected `FiberInfo` could name it, which is the ⊥ `calculus.Row.parent` spells with its `Root` sentinel. A row whose `parent` names no projected fiber renders at depth 0 rather than vanishing (the projection is total in its input). |
| `FiberInfo.label` | `-> str` | **the one place `FAILED` exists** (R-G): `"FAILED"` when `fiber.outcome is not None`, otherwise the `FiberState` name. Table 2's FAILED is this label. It renders the **origin** alongside, because a `"recovery"` failure is re-enterable and an `"iteration"` failure is not (§1.7), and an operator looking at a stuck composition needs to know which. `explain()` also renders what a failed fiber *would* be running against, which is what the `decide_refresh` ruling and **R-H** preserve. **The label is sticky and that is deliberate** (wave-6 integration): `registry` never clears `fiber.outcome`, and `decide_unload_exit` admits a `"recovery"` outcome back into reload, so a fiber that is ACTIVE and healthy again still reads `FAILED (recovery)`. `FiberInfo.state` is beside the label for a reader who wants where the fiber stands *now*; whether `explain()` should show both for such a row is an owner's call, not a defect. The exact strings — `FAILED (<origin>)`, and `explain()`'s `#uid ('name') LABEL[: outcome]` with an indented `running against: {…}` beneath it, nested by `parent` — are the port's, since this table fixes what is rendered and no format. |

### 1.16 `cordis.testing` — `drive`

A public path under the root gate. `drive` is not a paper term; the name is kept because it is the
right name for this seam on its own terms — the function *drives* one `ℑΓ` and performs nothing
else. **No migration argument is made for it**: R-F says no name from the present package survives
because of the present package, and that applies here too (OD-13).

| Name | Signature | Paper construct |
|---|---|---|
| `drive` | `async def drive[C = None](component: Component[C], config: C \| None = None, /, **provided: Any) -> Driven` | drives one component's `apply` against a stub `Context` with the named keys pre-bound, collecting the inverses it yields and performing nothing else. The unit-test seam: `ℑΓ` run with no registry, no tasks, no lifecycle. |
| `Driven` | `@dataclass(frozen=True, slots=True)` `class Driven:` `inverses: tuple[Inverse, ...]`; `bound: frozendict[...]`; `used: tuple[...]`; `raised: BaseException \| None`; `async def revert(self) -> None` | `revert` applies the collected inverses in LIFO order, which is how a unit test checks a component's own witness |
| `step_through` | `def step_through(effect: Effect, /) -> Iterator[Inverse \| None]` | one iteration at a time, for tests that need to interleave at a `Maybe(ℑ)` boundary — the granularity L-Divert's abort alternative falls at. **It covers the two *synchronous* `Shape`s only** (`"iterator"` and `"value"`/`None`) and raises `TypeError` **at the call** for `"aiterator"` and `"coroutine"`: the signature fixed here is a synchronous function returning a synchronous iterator, and nothing synchronous can advance an `__anext__` or an `await`. So it cannot step a `@component` async generator, i.e. the whole catalogue. Settled at the wave-4 integration as the honest reading of this signature rather than widened to `async def ... -> AsyncIterator[...]`, which would change a name §1 fixes. |

**What this seam deliberately does not simulate** (settled at the wave-4 integration, so a later
unit meets it here rather than as a surprise). `drive` is "no registry, no tasks, no lifecycle", and
each omission below **raises** rather than answering inertly, because a component that silently
passes through this seam and fails against a real `Runtime` is the one failure mode a test seam may
not have:

- **`ctx.effect` raises `NotImplementedError`.** Arming an effect needs a `Spawn`, which this seam
  has none of, and `Driven` has no field for a recorded-but-unperformed effect. So an
  effect-arming component — §1.10a's own worked example, `ctx.effect(start_server)` — is **not**
  unit-testable through `drive`; it belongs to U13's suite against a real `Runtime`.
- **`ctx.host` and `derive_for` raise**, `fiber.parent` raises, and no `notify` ever fires, so a
  component whose own provided key is also in its `inject` reads `InactiveAccess` here where a real
  `Runtime` would commit it on the next refresh.
- **O-Insert's eager disjointness premise is not checked**, so `ctx.use` raises no
  `ProvisionConflict`: `testing`'s §3.1 row has no `decisions` edge, and the seam has no registry
  to draw a `Claim` from, so that premise genuinely belongs to U13. `ctx.use` records the component
  in `Driven.used`, returns a **detached** row (fresh uid, `INACTIVE`, unbound `apply`, no derived
  context) and instantiates nothing — Algorithm 4 Lines 7–9 are not run.
- **A pre-bound dependency occupies its realm in the seam's `σ` with the driven fiber named as its
  `Impl.fiber`**, there being no second fiber to name, so a component that both injects and
  provides one key sees an `AlreadyProvided` whose message names itself as the holder.

---

## 2. Semantics: Algorithms 1–10 in Python

### 2.0 The decision/shell pair for each algorithm

| Alg | Paper | Pure decision | Shell |
|---|---|---|---|
| 1 | effect tracking | `effects.read_callback`, `effects.fold` | `engine.execute` (folding into a caller-supplied `Accumulator` sink and returning only the raise), `engine.arm`, `effects.Accumulator`, `effects.advance`, `effects.lifo` |
| 2 | coeffect operations | `coeffects.realm_of`, `coeffects.read`, `coeffects.plan_set`, `coeffects.plan_unset` | `context.Context.get`, `context.Context.set` |
| 3 | reactive notification | `decisions.candidates` | `registry.Runtime.notify` |
| 4 | component instantiation | `component.bind_config`, `decisions.plan_insert` (the disjointness premise) | `context.Context.use`, `registry.Runtime.instantiate` |
| 5 | component lifecycle | `decisions.target_view`, `decisions.resolve`, `decisions.decide_refresh`, `decisions.decide_reload_exit`, `decisions.decide_unload_exit` | `registry.Runtime.refresh` / `.divert` / `.reload` / `.unload` |
| 6 | proxy-mediated access | `decisions.resolve_access` | `context.Context.__getitem__` |
| 7 | realm reassignment | `composition.plan_isolation`, `composition.plan_splice`, `composition.affected` | `loader.Loader.patch_isolation` |
| 8 | module classification | `modules.classify_modules` | — (pure end to end; `loader.Resolver.imports` supplies the graph, it is not a shell half) |
| 9 | stale-entry detection | `modules.dependencies`, `modules.detect_stale` | — (pure end to end; `hmr` supplies the live entry list) |
| 10 | transactional reload | `modules.plan_module_reload` | `hmr.reload_modules`, `hmr.invalidate_caches`, `hmr.restore_caches` |

The §4.2 rules pair the same way: `calculus.applicable`/`apply_step` is the pure relation, `trace`
holds the histories the trace-level results are stated over, and
`registry`'s `refresh`/`divert`/`reload`/`unload` with `Context.use` and `Fiber.retire` is the shell
that realizes it inertially. §2.5a maps every line of Algorithm 5 onto the rule it realizes.

### 2.1 Algorithm 1 — `execute` and `arm`

```
async def execute(callback, guard, sink, *, epoch=None):    # Alg 1 Lines 1-8
    if not guard():                                  # Line 4, read ONCE ahead of Line 2:
        return None                                  #   for a "value" shape Line 2 IS the step
    try:                                             # Line 2
        shape, obj = read_callback(callback())        #   - and for a "value" shape Line 2 IS
    except asyncio.CancelledError:                   #   the step, so its raise is the
        raise                                        #   iteration's raise (corrected at the
    except BaseException as exc:                     #   wave-3 integration; see the bullet)
        return exc
    done       = False                               # Line 3: the accumulator is `sink`,
                                                     #   which the CALLER owns (see below)
    while not done and guard():                      # Line 4: consulted BEFORE every step
        try:
            match shape:
                case "aiterator" | "iterator":
                    done, value = await advance(shape, obj)   # Line 5, one loop, two shapes
                case "coroutine":
                    done, value = True, await obj             # eq. 19: ONE step, then done
                case "value":
                    done, value = True, obj                   # eq. 19: already in hand
        except asyncio.CancelledError:
            raise                                    # OD-6: the host's, not an outcome.
                                                     #   Every inverse so far is in `sink`.
        except BaseException as exc:
            return exc                               # §4.4 Failure: `sink` keeps the partial
        sink.push(value, epoch=epoch)                # Line 6, R-A: prepend, runs FIRST
    return None                                      # Line 8
```

- **The guard is read once ahead of Line 2, and a raise at Line 2 is the iteration's raise.**
  (Corrected at the **wave-4** integration, where this bullet said "Unconditional start (Line 2) —
  `callback()` runs before the first `guard()`" and contradicted the "Guard before every step"
  bullet below, which claims the effect is *never applied* when the guard is already false "for all
  four shapes". The paper breaks the tie and makes both readings right *there*: Algorithm 1 Line 2
  is `iter ← callback()`, which builds an `ℑΓ` iterator and applies nothing, so Line 4's
  guard-before-every-step covers every step the paper has. The port's `"value"` shape is what
  breaks it, because calling a plain-function callback **is** the effect — so with Line 2 outside
  the guard, a disarmed or stale `"value"`-shape effect was applied and the loop head then dropped
  the inverse it was holding, leaving it installed and unrevertible by any chain. That is OD-6's
  one prohibition ("nothing installed is unrecoverable") and the precise case line 2225 claims is
  closed structurally by Line 4. U8 shipped the weak reading on this bullet's old wording and
  reported the asymmetry; U11's review reproduced it through `ctx.set`, `ctx.use` and a bare
  `ctx.effect`. Reading the guard once as `execute`'s first statement is the fix: it makes "never
  applied" true for all four shapes, and the `"coroutine"` shape no longer builds a coroutine the
  loop will never await. Two `..._engine.py` tests asserted the old behaviour and were corrected
  with it; three `xfail(strict=True)` tests in `..._context.py` cleared.)
  On the open path nothing changed: `callback()` still runs before any step is taken, inside the
  `try`. For an async-generator *function* that only creates the generator
  object; none of its body runs until the first `anext`. For a plain-function callback, Line 2
  **is** the whole effect — the inverse is already in hand — and therefore a raise from it is
  §4.4's Failure, **returned** like a raise from any other step rather than propagated. (Corrected
  at the wave-3 integration: Line 2 sat outside the `try` and this bullet's own "Line 2 **is** the
  whole effect" was what made that wrong. §1.10a's single worked example for `on_raise` is exactly
  this shape — `ctx.effect(start_server)`, where `start_server` binds a port and returns the
  closer — and a propagating raise left `arm`'s wrapper unreached, so `on_raise` never fired, the
  fiber read healthy with a silently broken effect, and the error surfaced at teardown out of
  `shield(task)` where `unload` reads it as a *recovery* failure. The same raise out of `reload`'s
  Line 15 bypassed `decide_reload_exit` and never reached `fiber.outcome` with origin
  `"iteration"`. A `CancelledError` at Line 2 is re-raised, for the reason it is re-raised in the
  loop — OD-6.) Pinned by `..._engine.py::test_plain_callback_raise_is_returned_not_propagated`
  and `::test_plain_callback_raise_reaches_on_raise`.
- **The accumulator is a caller-supplied sink, not a returned value.** This is a deliberate
  deviation from Line 8's `return inverse`, and it is what makes every later guarantee hold under
  cancellation. A propagating `BaseException` returns no value, so a function that owned the chain
  as a local would discard every inverse the completed iterations produced, and whatever those
  iterations installed would be unrevertible for good — Corollary 69 broken and OD-6's own stated
  guarantee ("nothing installed is unrecoverable") contradicted by its own realization. With a sink
  every inverse is recorded **before any later await**, so a cancellation at any point, in `execute`
  or in a disposer awaiting it, leaves the chain complete and applicable. `reload` passes
  `fiber.dispose` directly, which is also what fixes the interleaving of §2.1's last bullet;
  `arm` passes an `Accumulator` its own closure owns.
- **One loop over all four shapes (Line 4 governs every one of them).** `"coroutine"` and `"value"`
  are **Definition 19's degenerate one-step iterators** (eq. 19, line 781), which is what §1.3
  already calls them, so they go through the same loop with `done` set after their single step
  rather than returning early. Special-casing them would skip Line 4's guard-before-the-first-step
  for the whole class of plain `async def` components that `Effect`'s `Awaitable[Inverse | None]`
  arm explicitly admits — their effect would be applied-then-reverted instead of never applied, and
  `reload`'s `lambda: fiber.target == target0` would never be evaluated for them at all, so
  L-Divert's iteration-level landing alternative and Theorem 71's staleness check would silently
  not exist for them, contradicting §2.5a's L15 row.
- **Guard before every step, including the first (Line 4).** A guard already false at entry means
  zero iterations, nothing advanced, nothing pushed: the effect is *never applied*, not
  "applied then reverted". That now holds for all four shapes — and it holds **because** the guard
  is read ahead of Line 2 (see the first bullet). For the `"value"` shape it is not true otherwise,
  because there Line 2 is the only step there is.
- **Four shapes, not three.** `Effect` admits a sync `Iterator` as well as an `AsyncIterator`, and
  a plain generator has no `__anext__`, so `await anext(obj)` would raise `TypeError` on it.
  `effects.advance` is the one-step helper that hides the `StopIteration`/`StopAsyncIteration`
  difference; §1.3's `Shape` and U2's brief both say **four**.
- **Fold before testing termination (Lines 6–7).** The terminal yield still contributes its
  inverse. Python cannot report `(value, done)` in one call and `return <value>` is illegal in an
  async generator, so the realization is: **yield every step normally, then raise
  `StopAsyncIteration` on the next call.** That costs one extra guard-gated pass compared with
  Algorithm 1's literal line count, with no `value` on it — which Line 6's `if value then` already
  tolerates. This is the Python replacement for the JS iterator protocol's combined signal.
- **LIFO (R-A).** `Accumulator.push` is `fold` — a prepend — so position 0 is the newest and `lifo`
  applies it first. Sequentially, never with `gather` (§1.3).
- **Two guards, one engine (line 3101).** `guard` is a parameter. `arm` passes `lambda: armed`;
  `reload` passes `lambda: fiber.target == target0`. There is no second loop.
- **Sync vs async inverses.** Algorithm 1 Line 16 calls `recover()` without `await`, but Algorithm
  5 Line 26 is `await fiber.dispose()` and the TS reference types the composite as
  `AsyncDisposable`. The port therefore lets an individual inverse be sync **or** async and makes
  every composite awaitable: **`lifo` awaits an inverse that returns an awaitable; `fold` stays a
  pure, synchronous prepend**. Putting the await in `fold` would make the one function Definition
  18's property tests run on impure and async, which §1.3 forbids outright. This is a deliberate
  deviation from Line 16's literal reading, justified by Line 26 and by the reference
  implementation.
- **Cancellation, stated once (OD-6 (a)).** `execute` **re-raises** `CancelledError` and never
  returns it: the inverses of the iterations that completed are already in the sink, so the partial
  chain survives, and the cancelled task finishes cancelled rather than finishing with a result.
  `reload` wraps its `execute` call in `try/finally` so its own exit bookkeeping still runs, and
  **never assigns a `CancelledError` to `fiber.outcome`** — a merely cancelled fiber must not become
  permanently un-re-enterable under `decide_refresh(failed=True)`, which is precisely what OD-6 (a)
  rules against ("a cancellation is the host's, not a component outcome"). An *ordinary* raise is
  returned, and that is the one `reload` records.

```
def arm(accumulator, callback, spawn, on_raise, *, label=None):   # Alg 1 Lines 9-18
    armed = True                                    # Line 10
    mine  = Accumulator()                           # this effect's own inverses (the sink)
    done  = None                                    # the shared completion record

    async def run():
        raised = await execute(callback, lambda: armed, mine)
        if raised is not None:  on_raise(raised)    # §4.4 Failure, AT THE RAISE
        return raised
    task = spawn(run())                             # Line 11 — footnote 2

    async def recover():                            # runs exactly once, for every caller
        cancellation = None
        try:
            try:
                await asyncio.shield(task)          # Line 15 — awaits what is in flight
            except asyncio.CancelledError as exc:   #   `execute` RE-RAISES a cancellation
                cancellation = exc                  #   (OD-6), so this can raise
        finally:
            await mine.run()                        # Line 16 — iterative, LIFO, and in a
        if cancellation is not None and not task.cancelled():   # `finally` or a cancelled
            raise cancellation                      # effect task strands every inverse the
                                                    # completed iterations produced

    async def dispose():
        nonlocal armed, done
        current = asyncio.current_task()            # reentrancy, BY IDENTITY, first, over
        if current is not None and (current is running or current is done):  # BOTH tasks
            raise ReentrantDispose(label)           # function can await (see below)
        if done is None:                            # first caller
            armed = False                           # Line 14 — BEFORE the await
            done  = spawn(recover(), undoing=True)      # a disposal task: shutdown
                                                        #   must NOT cancel it (§1.10c)
        await asyncio.shield(done)                  # Line 13 — at most once, for ALL callers

    accumulator.push(dispose)                       # Line 17, R-A: dispose runs FIRST,
    task = spawn(run(), eager=eager)                # Line 11 AFTER Line 17 (§11.16); `run`
                                                    #   records `running` = its own task
    return dispose                                  # Line 18 — synchronous return
```

- **`armed` flips before the `await` (Lines 13–15).** Reversing them would leave the guard passing
  while `dispose` is itself suspended on `task`, letting the loop take another step — "firing twice
  would apply an inverse at a state no application of the effect produced" (line 3096). It stays
  the flag that trips the guard, and it stays written before the first await.
- **At-most-once is a shared completion record, not a flag.** `armed` alone cannot carry it: a
  second caller reaching `if not armed: return` would believe disposal *finished* while the first
  caller is still suspended in `shield(task)` or inside an inverse. Two paths reach that, and both
  break something real. A component's background task calling the handle concurrently with
  `fiber.dispose.run()`'s own invocation of the same closure lets `unload` reset, discard the view
  and declare INACTIVE while an unset is still pending — so `provided(fiber)` is non-empty at a
  state O-Remove treats as clean, which is Corollary 69's premise gone. And a first caller
  cancelled while shielded would strand that effect's inverses permanently, every later call
  short-circuiting on the flag. So the first call stores the disposal work as a task on the closure
  and **every caller, the first included, awaits that same task under `asyncio.shield`**:
  "disposed" then means "its inverses have run" for every caller, cancelled ones included.
- **How an in-flight effect is awaited by dispose.** `armed = False` trips the guard, but only at
  the *next* step boundary: a long `await` inside one iteration is invisible until that iteration
  completes (author obligation). `shield(task)` then returns once `execute` has stopped, with
  exactly the inverses folded before the flip already in `mine`, and `recover` applies them. The
  `await` is **shielded** for the same reason `Fiber.__await__`'s is: one cancelled disposer must
  not cancel the effect every other waiter is watching.
- **Reentrancy is detected by identity, before any flag, over both tasks `dispose` awaits.**
  `dispose()` called from inside its own callback would await the task it is itself running in,
  whose future can never resolve. That case is the **first** call — `armed` is `True` and nothing
  has been recorded — so a "running" flag set only after `armed` is cleared is dead code and
  catches nothing, and `test_reentrant_dispose_raises` could not pass against it. Task identity is
  the test, it comes first, and it raises `ReentrantDispose` naming the component instead of
  hanging. `running` is the callback's task itself, recorded by its first line, because an eager
  start (§11.16) runs the callback before `spawn` has returned one. **The test covers `done` as
  well as `running`** (corrected at the wave-3
  integration, where U8's review found the gap by probing it): the inverses run inside `recover`'s
  task, so an *inverse* that calls its own effect's handle fell through to `shield(done)` and
  awaited the task it was running in — a hard deadlock, and the worse of the two cases, because
  that task is spawned `undoing=True` and §1.10c forbids `Runtime.shutdown` from cancelling it, so
  the hang outlasts the grace period and leaves the fiber UNLOADING for good. With the second arm
  the raise is reported for what it is, a bad inverse (§2.9), and the inverses behind it still run.
  The `done is not None` conjunct is load-bearing: `current_task()` is `None` when a coroutine is
  driven outside a task, and `None is None` would read as a reentrant call. Pinned by
  `..._engine.py::test_reentrant_dispose_from_an_inverse_raises`, which is bounded by
  `asyncio.timeout` so the unfixed shape fails rather than hanging the suite.
- **The unwind runs whatever ended the effect task (Lines 15–16).** Algorithm 1 prints
  `recover ← await task; recover()`, but `execute` **re-raises** a `CancelledError` (OD-6), so
  `shield(task)` can raise and the literal transcription would skip the unwind and strand every
  inverse the completed iterations produced — the one thing OD-6's own guarantee forbids. So
  `mine.run()` sits in a `finally`, and a captured cancellation is re-raised only when it was
  addressed to *this* disposal task (`task.cancelled()` tells the two apart, since `shield` keeps
  this task's cancellation off the effect task). An addition to two printed lines, not a change of
  their meaning; `..._engine.py::test_dispose_unwinds_after_a_cancelled_effect_task` is the test.
- **A raise reaches the fiber when it happens, not at teardown.** `execute` returns the raise and
  `arm`'s own wrapper hands it to `on_raise` immediately. Without that, an armed `ctx.effect` whose
  callback raised would leave the fiber ACTIVE with a silently broken effect, the error sitting in a
  completed task's return value until `dispose` re-raised it during teardown — where it would be
  reported as a *recovery* failure, which it is not. `Context.effect` passes the fiber's ordinary
  failure route (`outcome` with origin `"iteration"`, then `host.divert(fiber, NoTarget)`), so a
  plugin whose `ctx.effect(start_server)` callback raises `ConnectionRefused` is reported as failed
  at that moment and `inspection` shows the outcome. `dispose` therefore does **not** re-raise it.
- **Scheduling (footnote 2, lines 3244–3248).** `arm` calls `spawn` **synchronously,
  immediately**, and requires a running loop. `spawn` is the `Runtime`'s, so the task joins the
  owned set and no transition is ever an unreferenced task; `engine` itself never touches
  `asyncio.ensure_future`, `create_task` or `TaskGroup` (§1.10c). `Context.effect` asks for an
  eager start (§11.16), so the state immediately after `ctx.effect` returns holds what the
  callback did up to its first suspension. `Context.use` does not.
- **Cancellation.** `execute` does not catch `CancelledError` into the failure route; every inverse
  it produced is already in its sink and it re-raises, leaving the accumulator holding everything
  installed so far (OD-6, and the bullet under `execute` above — this is one story told in one
  place).

### 2.2 Algorithm 2 — `get` and `set`

`get`: `realm_of(self._realms, key)` then `read(self.host.store, ...)`. One resolution, no
precondition check, no raise, returns `None` for absent (the key's `view` applied if it declares
one — OD-5).

`set` is **two halves, and which half holds which check is the ruling**:

1. **Synchronously, in `set` itself, before `ctx.effect` is called:** resolve the realm once and
   call `plan_set`, which checks Definition 20's `ρ(k) ∉ dom(σ)` *and* Definition 48's
   `dom(σ_n) ⊆ p_n`. On refusal `set` **raises to its caller** — `AlreadyProvided` or
   `UndeclaredProvision` — having mutated nothing, registered no effect and fired no notify, which
   is Definition 19's "signalled as an error producing no transition" realized where the caller can
   see it. A check written inside the callback instead would run in the task `ctx.effect` spawned,
   long after `set` returned; the exception would reach nobody and sit unretrieved until GC, and the
   fiber would reach ACTIVE with a provision it never installed — so `dom(σ_n)` would be missing a
   key of `p_n`, Definition 76's totality would fail silently, and Lemma 77 and Theorem 80 would
   lose their hypothesis. That is the error the design must not make, and it is why the check is
   eager.
2. **Inside the one `ctx.effect` callback** (line 3118: "coeffect provision is a `ctx.effect` call
   and inherits its automatic tracking and recovery"): re-check the slot against the store as it now
   is, commit the `Impl`, `notify(ctx, {key})`, and return an inverse that deletes from **the same
   closed-over realm** (OD-4) and notifies again. A re-check that now fails means the realm was
   taken in the window — a location refusing, which is exactly §4.4 Failure's subject — so the
   callback raises and the *providing* fiber takes the ordinary UNLOADING route to INACTIVE with the
   error as its outcome. Nothing is lost silently in either half.

The mutation always precedes its notification in both directions, so a dependent is never
classified against a half-applied state. The handle the caller gets is `ctx.effect`'s `dispose`
(idempotent, at most once), not the raw inner inverse.

### 2.3 Algorithm 3 — `notify`

`Runtime.notify` projects every registry row into a `Candidate` — with its **resolved** realm and
delimiter tables, §1.2b — calls `decisions.candidates(keys, rows, decisions.realm_test(own_realms))`,
calls `refresh` on each returned uid, and returns the fibers. The `key ∈ fiber.inject` half of
Line 5 is `candidates`' own and is not in the closure (§1.7). `refresh` is
synchronous and spawns at most one task per fiber, so the whole notification round completes
before any spawned transition has necessarily progressed — which is exactly what "returns the
fibers it re-evaluated so that a caller can wait for them" (line 3140) needs. No traversal order
is promised and no test may assert one: the rules are nondeterministic (lines 1913–1917) and
Theorem 80 guarantees order-independence of the *result*, not of the trace.

### 2.4 Algorithm 4 — `use`

Order is fixed: check O-Insert's disjointness premise **eagerly and synchronously**, at `(key,
realm)` pairs (§4.4 line 2927), raising `ProvisionConflict` to the caller (the §2.2 ruling, for the
same reason) → `host.instantiate`: fresh uid, construct `Fiber` (`parent` must be a registered
context or the root, which is O-Insert's `π ∈ dom(F_γ) ∪ {root}`), derive `fiber.ctx`, bind
`fiber.apply` → **then** `ctx.effect(callback)` → return the fiber. `Context.set` re-checks
`key ∈ fiber.provide` so Definition 48's "no key outside `p`" is structural at both ends.

**The registry insertion is inside the callback.** Table 2 (line 3023) reads Algorithm 4's
`callback` as O-Insert and the closure it returns as O-Retire, and Algorithm 1 Line 4 consults the
guard before the first step — so a `ctx.use` on an already-disarmed parent effect must leave the
child *never applied*. Inserting eagerly instead would leave that fiber in the registry holding its
provision claim against O-Insert's `∀m. p ∩ p_m = ∅` premise (line 1747) with nothing to retire it,
and `relied`, `quiet` and `plan_insert` all range over the whole registry. So the callback
**re-checks the premise and only then inserts** — a lost race raises, which is the Failure route —
and calls `refresh(fiber)`.

**The re-check must not see the inserting fiber's own row, and that fixes the order of the two
writes** (corrected at the wave-3 integration; U7's review found it). `plan_insert` has **no
`m ≠ n` conjunct and cannot have one**: `Claim` is a projection of a registry row, and at the eager
check in `use` the claimant has no row and no uid to compare against (§1.7). So a `Claim` carrying
the claimant's own provision reads as a conflict with itself, and an earlier wording of this
paragraph — "the callback inserts, re-checks the premise" — made **every** `ctx.use` with a
non-empty `provide` raise `ProvisionConflict(key, realm, fiber.uid, None)` against itself and take
the Failure route. The two available spellings are to re-check *before* inserting, or to re-check
after against `rows` with `row.uid != fiber.uid` filtered out; both are correct because the
registry insertion is synchronous and the pair is one await-free block, and **re-check-then-insert
is the one to write**, because it needs no filter, is what the eager check already does, and leaves
`plan_insert`'s premise quantified over exactly the registry the insertion is checked against.
**It is what is written, since the wave-4 integration.** It was unreachable while `HostLike`'s only
registering member was `instantiate`, so U11 shipped the filtered form and reported the cost;
`HostLike.insert` (§1.2b, §1.10c) is now the registering member, `instantiate` is Lines 7–9 alone,
and `Context.use`'s callback re-checks → `host.insert(fiber)` → `host.refresh(fiber)` with no
filter and no `exclude` parameter on `Context._claims`. The deviation's cost is gone rather than
accepted: a `use` whose callback never runs now registers nothing, where before it left an
INACTIVE, un-retired, never-refreshed row `remove` could never drop. Pinned by
`..._context.py::test_use_recheck_fails_when_a_claim_lands_in_the_window` and
`::test_an_early_disposed_use_leaves_no_live_child`, both of which asserted the opposite before.
Pinned from the pure side by `..._decisions.py::test_plan_insert_has_no_self_conjunct`;
`..._lifecycle.py` owes it the end-to-end test that a provider's own `ctx.use` reaches ACTIVE.

**The callback's first test is `fiber.retired`, ahead of the re-check, and a retired fiber is
never inserted at all** (added at the wave-7 integration; HMR's rollback is what found it, and
it is the one place the §1.14 transaction's all-or-nothing claim was false). A `Fiber` object
exists from `host.instantiate` onward while its row does not, so `fiber.retire()` is reachable
in the window between the arming and the callback — `Loader._retract` takes exactly that route,
retiring a replacement a `revise` has only armed, and the `await fiber` that follows settles a
fiber whose lifecycle never started. `arm`'s guard does not close it: the retirement is of the
**child**, not a disposal of this effect, so `armed` is still true and the callback still runs.
Inserting then is not O-Insert's conclusion in the first place — `γ[n ↦ ⟨d, p, e, π, ∅, ⊥,
𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾⟩]` writes `τ = ⊥` at a fresh name (line 2117, "O-Insert sets `τ = ⊥` at a name not
already present") — and what it produced instead was Lemma 62(2)'s vestigial row, retired and
INACTIVE, holding a provision claim `Loader._retract` had already decided not to O-Remove
(`_registered(fiber)` is false while the row is absent). The next O-Insert at those keys then
raised `ProvisionConflict` against a dead fiber nothing could drop. So the retired fiber is
**never applied** — the same answer this section already gives a `use` whose parent effect was
disarmed first — and the callback returns `None` rather than the O-Retire closure, there being
no row to retire and `fiber.retired` already ⊤. **The order is load-bearing on its own:** a
retired fiber has withdrawn its claim by the act of being retired, so the window is free for
someone else to take, and reading the premise first would raise `ProvisionConflict` and send a
healthy parent down §4.4's Failure route over a child already out of service. Pinned by
`..._context.py::test_a_fiber_retired_before_its_own_o_insert_is_never_inserted` and
`::test_the_retirement_test_precedes_o_inserts_premise`, with the endpoint at
`..._hmr.py::test_rollback_reinstalls_the_provision_of_an_entry_that_swapped`. `Context.set`'s
callback needs no counterpart: it installs for `self._fiber`, whose own accumulator holds this
effect's `dispose`, so the only route to a stale `set` is through the guard that already closes
it. The alternatives were both refused — making `Loader.revise` await its replacement's
registration contradicts line 3399's "complete once its instantiations and retirements have been
*issued*", and having `_instantiate` hold the `Dispose` so `_retract` could disarm it needs
`Context.use` to return one, which §1.10a fixes at `FiberLike`.

**`Context.use` fills the conflict's two fibers in.** `plan_insert` returns
`ProvisionConflict(key, realm, row.uid, None)` — a uid for the holder, nothing for the claimant —
so the message degrades to "fiber None cannot provide 'db' … fiber 7 already claims it" instead of
§1.1's "#7 ('postgres')". `use` is where both fibers are in scope, so it re-raises: the holder is
`self.registry[conflict.holder]` when that uid is still registered, and the claimant is the fiber
being inserted at the re-check (at the eager check there is no claimant yet, and `None` is the
truthful answer). This is the convention §1.10a already applies twice — `set` owes
`UndeclaredProvision` its fiber, `effect` owes `DeadContext` its fiber — and widening `Claim` or
`plan_insert` instead would put a shell shape into a pure module for a message's sake.

**The O-Retire closure goes through the same inertia check `refresh` does.** Algorithm 4 Lines 5–6
write `fiber.target ← ⊥` and then call `unload(fiber)` *directly*, with no counterpart of Algorithm
5 Line 5. Taken literally in asyncio that spawns a **second concurrent unload for a fiber already
mid-transition and applies its inverses twice**. The case is concrete: a child C declares `k` from
provider X; X enters UNLOADING, `notify(k)` refreshes C, `C.inertia` becomes `task(unload(C))`;
meanwhile C's parent P is retired, P's accumulator runs the `use` dispose, whose inverse is this
closure, which sets `C.target = ⊥` and spawns `unload(C)` a second time. Both tasks run notify and
drain and then `await fiber.dispose()`; whichever arrives first has not yet reached Line 27's reset,
so the same accumulator is applied twice — "firing twice would apply an inverse at a state no
application of the effect produced" (line 3096). The second spawn also overwrites `fiber.inertia`,
orphaning the first handle so `settle()` and every drain stop tracking it. The fix is two writes and one call: the closure is
`fiber.retired = True; host.divert(fiber, NoTarget)`, so Algorithm 5 Lines 5–11 run exactly as
`refresh` runs them and a transition in flight **chains at its own exit** instead of a second task
being created. Passing ⊥ explicitly rather than recomputing is what keeps the paper's intent — by
the time a retiring parent's accumulator runs, the child's own providers may already be gone and a
recomputation could race — while the shared inertia check keeps the invariant.

**The closure writes the retirement flag, and that is not optional.** Definition 52 states what the
yielded inverse *is*: "it yields as its inverse the **O-Retire** of the fiber so instantiated", and
O-Retire's conclusion is `γ[τ_n ↦ ⊤]`. Algorithm 4 Lines 5–6 write only `fiber.target`, and the
paper's own gloss two paragraphs later explains why that is presentational — "Retiring a child sets
`τ` and **so** takes its target view to ⊥, after which the ordinary rules carry it back to
`𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`": the ⊥ is the *consequence* of `τ`, written out as a shortcut. Taking Lines 5–6
literally and leaving `τ` at ⊥ breaks two things. The next `notify` → `refresh` recomputes
`target_view(retired=False, …)` and can **reactivate** a child whose parent's accumulator has
already run — exactly what lines 2956–2957 forbid ("would activate with its creator gone"). And
`O-Remove`'s `τ_n = ⊤` premise could then never hold, so the fiber is unremovable and
`Loader.revise` can never reinsert at its keys (§1.10c). So the closure writes `retired` — the
monotone write, the same field `Fiber.retire` writes, with no API that writes it back — and the
explicit `NoTarget` handed to `divert` is **only the target snapshot**; `τ` is what withholds
reactivation. `..._lifecycle.py::test_retired_child_does_not_reactivate` is the test: retire the
parent, let the cascade settle, then make the child's declared keys reappear and assert the child
stays INACTIVE.

`use` must be called from inside a running iteration or the bootstrap, so `ctx.effect` has a parent
accumulator to chain onto.

### 2.5 Algorithm 5 — `refresh`, `reload`, `unload`

```
def refresh(fiber):                                         # Alg 5 Lines 1-2, synchronous
    self.divert(fiber, decisions.target_view(...))          # Line 2 — inject=fiber.inject.keys()

def divert(fiber, target):                                  # Alg 5 Lines 3-11, synchronous
    match decisions.decide_refresh(target=target, recorded=fiber.target,
                                   in_flight=fiber.inertia is not None,
                                   failed=fiber.origin == "iteration"):  # NOT `outcome is not
                                   #   None`: see below
        case "none":    return                              # Line 3 — idempotence
        case "record":  fiber.target = target; return       # Lines 4-5 — inertial no-op
        case "load":    fiber.target = target               # Line 4
                        fiber.state  = LOADING              # Line 7
                        fiber.inertia = self.spawn_transition(
                            reload(fiber, target))          # Line 8 — the DECIDED target
        case "unload":  fiber.target = target               # Line 4
                        fiber.state  = UNLOADING            # Line 10 — L-Leave, out of
                        fiber.inertia = self.spawn_transition(unload(fiber))  # service first
```

**Two corrections to the block above, both made at the wave-3 integration and both found by U7.**

1. **`failed` is `origin == "iteration"`, never `outcome is not None`.** The line read
   `failed=fiber.outcome is not None`, which contradicts §1.7's `decide_refresh` row, §1.7's
   `Origin` row, §1.7's `Quiescence` row (whose whole purpose is to keep `has_outcome` and this
   narrower `failed` apart) and §2.5's own Failure paragraph below. Typed as printed, every
   `"recovery"` failure withholds re-entry **for ever** from a fiber whose environment is healthy —
   the one thing `Origin` exists to prevent — and no decision-level test can catch it, because
   `..._decisions.py::test_recovery_failure_does_not_withhold_re_entry` tests the decision and this
   is the shell's argument to it. U13 owns the line; `..._lifecycle.py` owes it a test that a
   recovery-failed fiber reloads when its target returns.
2. **`target_view` takes a key *set*, `resolve` takes the mapping.** Pass
   `inject=fiber.inject.keys()`: `FiberLike.inject` is a `frozendict`, which is a `Mapping` and not
   a `Set`, so handing it to `target_view` directly is a strict-mypy error. The split is
   deliberate — only `resolve` needs the declared metadata — and
   `..._decisions.py::test_resolve_and_target_view_agree` is the worked example.

**The `"unload"` branch is unreachable from `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, and the early return below is what keeps it
so** (ruled at the wave-3 integration; see the `resolve`-returning-`None` paragraph). Line 10 is
**L-Leave**, whose premise is `θ = Active`, and nothing in Algorithm 5 guards it, because in the
paper's synchronous reading a fiber at `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` always has ⊥ recorded and Line 3 returns first.
The port must preserve that implication rather than add a state test here: an INACTIVE fiber
holding a stale non-⊥ target would be sent to UNLOADING to drain nothing and revert nothing, a
state sequence no rule models and one U19's shell-versus-`calculus` conformance is specified to
see. The implication is maintained at the one place that can break it (the early return), not by a
guard in `divert`, so that Line 4's write stays unconditional and `failed` stays Line 5's business.

**`divert` hands `reload` the target it decided on.** Algorithm 5 Line 13 re-reads `fiber.target`,
which is harmless in the paper's synchronous reading of Lines 2–14 and is not harmless once Line 8
spawns a task: in the window between the spawn and the task's first line, a provider can enter
UNLOADING or a `set` inverse can withdraw a binding, and an in-flight `record` can rewrite
`fiber.target` to ⊥. Line 13 would then snapshot ⊥, the guard `fiber.target == target0` would
compare ⊥ with ⊥ and *pass*, `resolve` would return `None`, `committed` would be `None`, and `apply`
would run in an unsatisfied environment where every `ctx[key]` raises `InactiveAccess`. The fiber
would land INACTIVE with an outcome and, `decide_refresh` refusing re-entry to a failed fiber, be
permanently dead with a perfectly healthy environment. That violates Theorem 70(1)
(`step = L-Begin(m) ⇒ γ ⊨ d_m`) and Theorem 73's progress, and it is a window the port's spawn
introduces rather than one the paper has. `reload(fiber, target)` closes it: the guard compares
against the value the decision was made on.

`divert` exists because Algorithm 5 Lines 4–11 have **two** callers, not one: `refresh`, which
computes the target first, and Algorithm 4's O-Retire closure, which passes ⊥ (§2.4). Routing both
through it is what prevents the double-unload the literal reading of Algorithm 4 Lines 5–6 produces.

```
async def reload(fiber, target0):                           # Alg 5 Lines 12-23
  restart = False                                           # the early-return ruling, below
  try:                                                      # nothing may escape and leave
    view = decisions.resolve(...)                           # Line 14   ─┐ one synchronous
    if view is None or decisions.target_view(...) != target0:#  inertia set (see below)
        fiber.state   = INACTIVE                            #   no L-Begin happens, so the
        fiber.target  = NoTarget                            #   fiber goes back to Definition
        fiber.inertia = None                                #   49's fresh tuple ...
        restart = True                                      #   ... and re-decides in the
        return                                              #   `finally`, NOT here
    fiber.committed = view                                  # Line 14   ─┘ block, no await
    raised = await engine.attempt(fiber.apply,             # execute, §11.19
                 lambda: fiber.target == target0 and fiber.origin != "iteration",  # §11.20
                 fiber.dispose, epoch=fiber.dispose.epoch)   # Line 15 — folds straight in
                                                            # Line 16 is now a no-op
    match decisions.decide_reload_exit(target=fiber.target, started_against=target0,
                                       raised=raised is not None or fiber.origin == "iteration"):
        case "active":        fiber.state = ACTIVE           # Line 18
                              self.notify(fiber.ctx, provided(fiber))      # Line 19
                              fiber.inertia = None           # Line 20
        case "chain_unload":  if raised is not None and fiber.origin != "iteration":   # §11.18
                                  fiber.outcome, fiber.origin = raised, "iteration"
                              fiber.state   = UNLOADING      # Line 22
                              fiber.inertia = self.spawn_transition(unload(fiber))  # L23
  except BaseException:                                     # incl. CancelledError
    fiber.state = UNLOADING                                 # await-free, so uninterruptible:
    fiber.inertia = self.spawn_transition(unload(fiber))    #   inertia is NEVER left stale
    raise                                                   # OD-6: never an outcome
  finally:
    if restart:  self.refresh(fiber)                        # the early-return ruling, placed
                                                            #   past the handler above (below)
```

```
async def unload(fiber):                                    # Alg 5 Lines 24-34
    cancelled = None
    try:
        self.notify(fiber.ctx, provided(fiber))             # Line 25's notify
        while relying := self._relying(fiber):              # Line 25's wait: ¬relied_n
            ...refresh them, wait for one transition      #   (§11.15), never re-raising;
            ...what one raised: "recovery" outcome        #   break once none is moving
        try:     await effects.unwind(fiber.dispose.chain)  # Line 26 — LIFO, sequential
        except asyncio.CancelledError as exc:  cancelled = exc
        except BaseException as exc:
            if fiber.outcome is None: fiber.outcome, fiber.origin = exc, "recovery"
    except asyncio.CancelledError as exc:  cancelled = exc
    finally:                                                # every line below is await-free,
        fiber.dispose.reset()                               #  so nothing can interrupt the
        fiber.committed = None                              #  recovery: Line 27 bumps epoch,
        match decisions.decide_unload_exit(                 #  Line 28 AFTER Line 26
                target=fiber.target, outcome=fiber.outcome, origin=fiber.origin):
            case "inactive":     fiber.state = INACTIVE; fiber.inertia = None  # L30-31
            case "chain_reload": fiber.state = LOADING                         # Line 33
                                 fiber.inertia = self.spawn_transition(
                                     reload(fiber, fiber.target))              # Line 34
                                 #  ^ the chain's begin is counted HERE, inside the
                                 #    finishing task, so the count never reaches zero
                                 #    between the two transitions (see the rule below)
    if cancelled is not None:  raise cancelled              # OD-6: propagate, not an outcome
```

There is no FAILED branch: under **R-G** a failed fiber lands `INACTIVE` with `outcome` set, which
is what makes it removable by O-Remove and so what makes §4.4's revision composite — failure's only
exit — actually reachable. `inspection` renders the label.

**Both transitions have a terminal handler, and that is what makes UNLOADING able to end.** Line
25's drain (§11.15) waits on its dependents' transition tasks with `asyncio.wait`,
which raises nothing of theirs: what one raised is read off the task and recorded as a
`"recovery"` outcome, and a dependent's cancellation is its own. A relying row with nothing in
flight after its refresh is not waited for, so the drain cannot block on a row no rule will
move. A cancellation of the unload itself is caught and falls through to Line 26 (§10.3).
Lines 27–34 run in a **`finally`** whose every statement is await-free and therefore
uninterruptible, forcing a settled state and clearing or replacing `inertia` before any
`CancelledError` is re-raised. `reload` carries the same wrapper for the same reason: **no
escaping exception may leave `inertia` non-`None`**, because that one field is what `quiet`,
`settle()` and every `Fiber.__await__` read.

**The quiescence accounting, stated in exactly one place: `spawn_transition` owns both halves, and
no transition body ever counts.** `spawn_transition` increments the count, creates the task, and
attaches a **done-callback that decrements it** (the same callback that discards the task from the
owned set), so every path out of `reload` and `unload` — the normal exits, the `resolve is None`
early return, `reload`'s re-raising handler, `unload`'s `finally`, and a cancellation anywhere —
decrements exactly once, because a task runs its done-callback exactly once however it finishes.
There is no `_end_transition()` call in any transition body, and a design that had one would be
wrong in both directions at once: `reload`'s handler re-raises *and* spawns `unload`, so an
end-call there would be skipped on the raise path (the count leaks, `settle()` never returns) or
paired with the chained `unload`'s own end-call (the count double-decrements, `settle()` returns
mid-transition). **The chain is why the order matters.** Lines 22–23, Lines 33–34 **and
`reload`'s early-return `refresh`** — three sites, not two, since the integration's ruling added
the third — call `spawn_transition` for the *next* transition from **inside** the finishing one
(the third does it transitively, through `refresh` → `divert`, in the `finally` and so still
inside the task), so the new begin is
counted before the finishing task's done-callback fires and the count never touches zero between
two chained transitions — which is what §1.10c means by "a transition that ends by starting another
is accounted for before the count is re-read". `settle()` resolves a shared future when the count
reaches zero, and because only `spawn_transition` moves the count, `quiet` and `settle()` cannot
disagree. U13's reviewer checks this against §2.5a as one rule, not as five call sites.

**`resolve` returning `None` is specified, and the port writes INACTIVE rather than running
`apply`.** Line 13's re-read is gone (above), but the live store can still have moved between the
decision and the task's first line, so `resolve` can legitimately find a key unresolved. The paper
does not say what then happens, because in its synchronous reading it cannot happen. The ruling:
**do not run `apply`** — write `state = INACTIVE`, leave `committed = None` and `inertia = None`,
and return (the transition's end is `spawn_transition`'s done-callback, as on every other path), so
the **L-Begin never happens at all** and the fiber re-begins from `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`. Writing INACTIVE
straight out of LOADING is a state write Algorithm 5
does not print, and it is named here as a ruling: its justification is that the pair
`divert`-then-`reload` is then atomic *in effect*, because no rule-level step was taken, which is
what Theorem 70(1) and Theorem 73 require and what running `apply` against an unsatisfied
environment would destroy.

**And the early return must also write `fiber.target = NoTarget` and then `refresh` itself**
(ruled at the wave-3 integration, from U7's review; the two halves are one ruling because each
leaves a defect the other closes). An earlier reading of this paragraph said only "the next notify
re-begins it", and left the recorded target where the decision had put it. Both halves of that are
wrong:

- **Leaving a non-⊥ target recorded on a fiber that is INACTIVE and holds nothing is the one way
  to reach `divert`'s `"unload"` branch out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`.** The chain is concrete: C is diverted
  to `"load"` against `{k: P}`; before C's `reload` task runs, P enters UNLOADING in its own
  `divert`; C's `reload` finds `resolve` is `None` and returns INACTIVE with `{k: P}` still
  recorded; P's `unload` then notifies at Line 25 and `decide_refresh(target=⊥, recorded={k: P},
  in_flight=False, failed=False)` answers `"unload"` — so a fiber that is already INACTIVE and
  holds nothing is marked UNLOADING and given a transition whose drain and recovery have nothing
  to do. It settles, but **L-Leave's premise is `θ = Active`** and the sequence has no rule behind
  it. Writing ⊥ here makes the later notification Line 3's `"none"` instead, which is the paper's
  own reading of a fiber that holds nothing and wants nothing.
- **"The next notify" may already have happened, and then nothing re-begins the fiber at all.** If
  a notify lands while the `reload` task is merely queued, `decide_refresh` answers `"record"`
  (`in_flight` is true) and writes the *new* target T2. The task then takes this early return
  because the live view no longer matches `target0`. With T2 left recorded, the fiber sits INACTIVE
  while its environment is satisfied at T2, and the **next** `refresh` computes T2 again, compares
  equal and answers `"none"` — for ever. Theorem 73's progress is lost to a fiber nothing will ever
  start. Writing ⊥ repairs the comparison (any non-⊥ recomputation is then a `"load"`), and the
  explicit `self.refresh(fiber)` closes the window outright: `inertia` is already `None`, so the
  re-decision is `"load"` against the live target, or `"none"` if that target really is ⊥. It
  cannot spin — `resolve` is `None` exactly when `target_view` is ⊥ (§2.5's agreement), so every
  further turn is driven by a real store change — and the chained `spawn_transition` runs **inside**
  the finishing task, so the quiescence count never touches zero between the two, exactly as at
  Lines 22–23 and 33–34.

**Where that `refresh` sits is load-bearing: past `reload`'s own handler, never inside it.** The
early return is inside the `try` whose `except BaseException` arm writes UNLOADING and spawns an
`unload`, and `refresh` is *not* raise-free — it reaches `divert`, `spawn_transition` and `spawn`.
Called from inside the `try`, a raise from it would land in that arm and mark a fiber that is
already INACTIVE with ⊥ and no inertia as UNLOADING with a fresh `unload` task: the very vacuous
transition this ruling exists to remove, reached by a second door — and if the re-decision had
already set `inertia`, the handler would overwrite the handle and orphan that task, which is the
one thing §2.5's ordering constraints forbid outright. So the early return sets a flag and the
re-decision happens in the `finally`, after the handler can no longer see it. A raise from
`refresh` *there* propagates out of the transition task, which is sound in both directions: it
raised either before spawning (state INACTIVE, `inertia` `None` — settled, and `quiet`) or after
(`inertia` holds a live transition), so no path leaves `inertia` stale.

The cost is that `inspection.explain()` shows ⊥ rather than the target the abandoned decision was
made against. That is the honest rendering: the fiber is not running against anything, and §1.10b
already requires a fiber that holds nothing to carry ⊥ ("`refresh`'s Line 3 comparison is only
correct if a fresh fiber's `target` is already the ⊥ sentinel"). The alternative ruling considered
and rejected was a state test in `divert` suppressing the `"unload"` branch while the fiber is
INACTIVE with `committed is None`: it hides the second defect instead of fixing it, puts a
precondition Algorithm 5 does not print into the one function two callers share, and makes Line 4's
unconditional write conditional in all but name. `..._lifecycle.py` owes this ruling two tests: the
vacuous UNLOADING never happens, and a fiber whose `reload` lost the race still reaches ACTIVE
without a further `notify`.

Ordering constraints, each load-bearing and each named by the paper (lines 3286–3297):

| Constraint | Why |
|---|---|
| Line 13's snapshot is **passed in by `divert`**, not re-read, and Line 14 is in the same await-free block with it; `decisions.resolve` is sync | the committed view must be the resolution the *decided* target was computed against, and a re-read would admit a ⊥-versus-⊥ false pass (above) |
| a `resolve` of `None`, or a live `target_view` no longer equal to the decided target, **skips `apply` entirely**, writes INACTIVE **and ⊥**, clears `inertia` and then `refresh`es | no L-Begin may happen at a state that does not satisfy `d_n` (Theorem 70(1)). The ⊥ and the re-`refresh` are what keep the fiber re-startable and keep L-Leave unreachable from `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` (the ruling below) |
| Line 14 commits **before** Line 15 runs `execute`; Line 28 discards **after** Line 26 has run every inverse | "a fiber reads the same bindings for as long as it is loaded, its own teardown included" (line 3288) — a stage inside the fiber's own teardown that reads `ctx[key]` still resolves |
| Line 10 writes UNLOADING **before** the task is created | the L-Leave step: the fiber drops out of `σ_γ` (ACTIVE-only, eq. 46) so dependents recompute an unsatisfied target *before* any inverse is scheduled |
| Line 25's drain sits **ahead of the whole recovery**, never inside one inverse | `fiber.dispose` initiates its effects concurrently, and "a wait placed within one of them would leave the rest unordered" (line 3296) |
| Line 25 **waits on committed views** (`decisions.relied`), not on whom its notify selected | Definition 54 is L-Unload's premise; the printed line selects from `dom(σ_n)`, which does not name every holder (§11.15) |
| **Line 16 disappears**: `execute` folds each inverse straight onto `fiber.dispose` as it is produced | it is unconditional in the paper for one reason — a diverted reload must still carry the partial inverses, because `unload` is about to need them — and a sink makes that true by construction, under cancellation as well as under a raise. See the deviation below |
| Line 25's drain never re-raises what a dependent raised, and Lines 27–34 run in an **await-free `finally`** | UNLOADING must be able to end (Theorem 73(2)); an escaping exception would leave `inertia` set and `quiet` false forever |
| Line 5's inertia check creates **no second task** while one runs, **and Algorithm 4's retire closure goes through it too** | the whole mechanical content of inertia (§4.4): the in-flight transition observes the new `fiber.target` at its own exit check and chains. Algorithm 4 Lines 5–6 omit the check and would spawn a second unload, applying one accumulator twice (§2.4) |
| `divert` is the **only** caller of `spawn_transition`, and `Runtime.spawn`/`.spawn_transition` the only task factory | footnote 2; the owned task set plus the `TaskGroup` prohibition of §1.10c; and the quiescence unit of §1.10c, which `settle()` agrees with by construction |
| the guard closes over `target0` **by value**, and that value is `divert`'s argument | a target change mid-iteration is detected by comparing against the value the decision was made on |

**One accumulator cell, not two: a named deviation from Algorithm 1 Line 17 + Algorithm 5 Line 16.**
The paper has two cells. A nested `ctx.effect` during `apply` pushes its `dispose` onto
`fiber.dispose` **immediately** (Line 17), while `apply`'s own yielded inverses are collected
separately and prepended as a block only once `apply` finishes (Line 16). Teardown then runs every
`apply` inverse *before* any nested effect's dispose, rather than in creation order. The failure is
concrete: `apply` yields a pool-closing inverse, then calls `ctx.effect(start_worker)` whose inverse
stops the worker; `lifo` closes the pool first and the worker's teardown runs against a closed pool.
Theorem 16's exactness — each inverse meeting the state its own application produced — does not hold
across the two cells, so **R-A's LIFO claim and §7.1's "closed twice over" claim are the design's
own and were the overstated part**, not the paper's. The port therefore gives `execute` the fiber's
`Accumulator` as its sink, so an `apply` inverse and a nested effect's dispose land in **one
creation-order LIFO chain** as each is produced, and Line 16 becomes a no-op. The deviation is from
the printed operand order of two lines; what it preserves is Definition 18, Theorem 16 and the three
prose LIFO statements, which is the same trade R-A already makes about Line 6. `test_nested_effect_composes_lifo`
is written against the interleaved ordering, so the two-cell realization fails it.

**Inertia (§4.4, lines 2880–2900).** The port is an **inertial host, so L-Divert's *aborting*
alternative does not exist at either level** — "in an asynchronous host the iterations and the
inverses yield futures, so a map in flight runs to completion whether or not it is still wanted,
and the aborting alternative of L-Divert is not one such a host can offer. Such a host is inertial:
of L-Divert it takes the landing alternative alone" (lines 2882–2885). What lines 3280–3285 call the
two levels is **not** abort-versus-land: it is *where* the landing alternative is taken. At the
**transition** level `reload`/`unload` check the target at completion, which gives inertial chaining
across transitions (§4.4's mutual chaining). At the **iteration** level `execute`'s guard checks it
at each iteration boundary, which gives partial rollback within one transition (Theorem 71's
staleness check). Both are the landing alternative; the difference is granularity, and the finest
granularity an async host can land at is one iteration — never mid-iteration, which is exactly the
alternative the paper says it cannot offer. Nothing cancels `fiber.inertia` from outside. An inverse
in flight is likewise never declined: `unload` has no abort path (UNLOADING is left by L-Unload
alone, with no premise on the target view), and Lines 29–34 choose a *destination*, never whether to
recover.

**Failure (§4.4, lines 2901–2918).** A raise routes through the **same** UNLOADING path as any
deactivation — the drain and the recovery both run — so the fiber reaches a settled state "having
installed nothing" (Corollary 69). Per **R-G** that settled state is `INACTIVE` with the error in
`outcome`; it does not propagate to the parent and siblings keep running (lines 2911–2912, which is
also why the lifecycle may not use a `TaskGroup`). `decide_refresh` keeps **recording** a failed
fiber's target but never re-enters it, however many times that target changes (line 2910): the only
exit is the loader's revision composite, which builds a new `Fiber` — reachable precisely because
`θ` is `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` **and because `Runtime.remove` exists to drop the dead row at its keys**
(§1.10c). `quiet` admits a failed fiber whatever its target, which is **R-H**'s ground for not
pinning that target at ⊥ against Table 2's last row. **Only an *iteration's* raise withholds
re-entry:** line 2910 is specific — "an **effect function** that raised is not retried against an
unchanged environment" — and a `RecoveryFailed` raised by an *inverse* is a case the paper is silent
on, so the fiber carries the error's `origin` beside it (§1.7) and a recovery failure records and
re-enters where an iteration failure records and does not. Conflating the two would let one bad
inverse permanently withhold re-entry from a fiber whose target has meanwhile returned, which is a
rule with nothing behind it.

### 2.5a Algorithm 5, line by line, against the rule each line realizes

The reviewable contract for `registry.py`, and the artifact that makes the shell checkable against
`calculus.py` by reading rather than by running. It is also reproduced in `libs/cordis/CLAUDE.md`.

| Alg 5 | Rule | Why its position is load-bearing |
|---|---|---|
| L2 | — (`target(γ, n)`, Definition 53) | a pure recomputation; writes nothing |
| L3 | — | idempotence, which is what lets `notify` hand `refresh` the whole registry (line 3142) |
| L4 | — (the `target` field of Definition 49) | **unconditional** once L3 passes: Lemma 59(5) permits the write, and §4.4's "`quiet` admits a failed fiber whatever its target view" has content only if a failed fiber's target is still recomputed |
| L5 | the inertia restriction on L-Divert (line 2886) | a transition in flight is not joined by a second; it observes the new target at its own exit |
| L6–8 | **L-Begin** | only from `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, only on a non-⊥ target, and "read as requiring an error-free fiber" (line 2909) — which is why `failed` suppresses this branch and not L4 |
| L10 | **L-Leave** (Table 2 names L10 exactly) | the tag is written **before** the task exists, so the fiber leaves `σ_γ` and dependents recompute before any inverse is scheduled (line 3289) |
| L13–14 | **L-Begin's `ω`** | one synchronous await-free block, against the target `divert` **passed in** rather than a re-read: `ω` must be the resolution the decided target was computed against. A `resolve` of `None` here means **no L-Begin at all** — INACTIVE, ⊥ recorded, `inertia` cleared, and a re-`refresh` past the coroutine's own handler (the ruling in §2.5) |
| L15 | **L-Iter** / **L-Finish**, with the guard failing at a boundary ↦ **L-Divert** (Table 2 line 3026) | the landing alternative at iteration granularity; `execute` is the one engine, parameterized by the guard (line 3101), and it drives **all four** `Shape`s through the one guarded loop — a coroutine-shaped `apply` is Definition 19's degenerate one-step iterator and gets Line 4's guard like any other, or this row is false for every plain `async def` component |
| L15, a raise | **L-Divert-Fail** (§1.8) | L-Divert with the target-view premise dropped, "the iteration rather than the environment choosing the abort" (line 2906) |
| L16 | the accumulator write of L-Iter/L-Finish/L-Divert | **a no-op in the port**: `execute` folds each inverse onto `fiber.dispose` as it is produced, so the write the paper does here at the end is already done, unconditionally and interleaved with nested effects' disposes in creation order (the named deviation in §2.5). The property L16 exists for — a diverted reload still carrying its partial inverses — holds by construction, under cancellation as well as under a raise |
| L25–34, a drain raise or a cancellation | **L-Unload still reaching its destination** | the drain never re-raises a dependent's raise and L27–34 sit in an await-free `finally`: UNLOADING is left by L-Unload alone and must be able to end (Theorem 73(2)), so nothing may escape leaving `inertia` set |
| L17–20 | L-Finish landing with `target = ω` | ACTIVE, then L19's notify lets dependents see the new bindings; L20 clears inertia *after* the notify so a dependent's `refresh` sees the transition as finished |
| L22–23 | **L-Divert** → **L-Leave**, chained | the inter-transition chaining of §4.4 (line 2897) |
| L25 | **the guard on L-Unload** (Table 2 line 3030) | ahead of the whole recovery, never inside one inverse (line 3295) |
| L26 | **L-Unload**'s `g(γ) = δ` | LIFO and sequential (§1.3) |
| L27–28 | L-Unload's writes | reset then discard, both **after** L26, so a teardown stage can still read `ctx[key]` (line 3288) |
| L29–34 | **L-Unload**'s destination, and the mutual chaining of line 2899 | the exit chooses `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` or an immediate L-Begin; it never declines to recover |

**Self-overwrite is not observed, but it *is* visible** (lines 3277–3279, read with lines
1829–1830). `fiber.target` compares **provider uids**, so a provider mutating the value it bound
triggers no reload and the port adds no detector — that is what "not observed" means. It does
**not** mean the dependent reads a stale copy: the dependent's `fiber.committed[k]` and the store
slot are the *same* `Impl` object (**R-C**), and lines 1829–1830 say the value "is reached through
the view, since the provider's table holds that value". The test must therefore assert **both**
halves — no reload fires, *and* the dependent's next `ctx[k]` sees the new value — because a design
that cached the value at commit time passes the first half for the wrong reason.
Propagating a *replacement* is a withdraw-and-reinstall, which is a full ⊥ round trip: delete →
notify → dependents' target becomes ⊥ → UNLOADING → reinstall → notify → the dependent's
in-flight unload chains into reload at Lines 33–34. That round trip is precisely what inertial
chaining exists for and is a named test (T-L6).

### 2.6 Algorithm 6 — `ctx[key]`

Synchronous; nothing awaits. `Context.__getitem__` materializes the frame chain by walking
`fiber.parent.fiber` from `ctx.fiber` upward and hands it to `decisions.resolve_access`, which is
Algorithm 6 Lines 3–7 verbatim. The walk climbs **past** a fiber that neither commits nor declares
the key and terminates only at the root, so `UndeclaredAccess` means "no fiber from the accessor up
to the root declares this key", not "the accessing fiber did not declare it". It reads
`fiber.committed`, **never** the live store — that is what keeps a dependency readable to a
component whose own teardown was triggered by that dependency going away (line 3332), and it is
why Line 28 of `unload` discards the view only after every inverse has run.

**A frame of another realm is climbed past (a ruling: the printed algorithm has no realm test).**
An ancestor's committed view and declaration were resolved at the ancestor's own `ρ`. Where the
accessing context resolves `k` to a different realm, they are not `k` there (Definition 24), so
`Frame.same_realm` is false and Lines 4 and 5 are skipped for that frame. As printed, the walk
would hand an isolated subtree, through its ancestors, exactly the bindings the isolation was
drawn against, to a component that declares nothing. The accessor's **own** frame is never tested:
its view is what it was loaded with, and it reads it through its teardown even after a revision
has moved its realm (Theorem 70).

**`Context.seal(expose)` is `ρ` on the complement of `expose`.** `isolate` moves one key, and `K`
is open, so "every key but these" cannot be written as calls to it. A sealed context holds, in
place of a table, the exposed set and the realms it has drawn: a key that is not exposed, and that
no nearer `isolate` names, resolves to a realm of that seal's own, drawn at first use and kept. It
is derived like `isolate` (no inverse, no `notify`), and it is wiring isolation, not the sandbox of
§6.3: `ctx.host` and `ctx.fiber.parent` are still there.

**The error path is a ruling the paper does not make.** `ctx[key]` is called from inside a running
`apply`, so an `InactiveAccess` or `UndeclaredAccess` is indistinguishable, from `execute`'s point
of view, from any other exception an iteration raises. It therefore routes through §4.4's Failure
path: the fiber keeps the accumulator built before the failing step, takes the ordinary UNLOADING
route (drain, recover, discard), and settles `INACTIVE` carrying the access error as its outcome
(**R-G**), which `inspection` labels FAILED. §5.1.4 presents
Algorithm 6 as a pure access check and states no interaction with the Failure extension; the
alternative — letting these two bypass the lifecycle as programmer errors that crash the process —
is not ruled out by anything in the paper, but it would make one component's authoring mistake fatal
to every sibling, which §4.4 (line 2912) is explicit about not wanting.

### 2.7 Algorithms 7–9 — synchronous decisions, one awaited transition

**Algorithm 7 is a shorter route, and the revision composite is the semantics.** §4.4 Isolation
settles this before Algorithm 7 is written: "`isolate` … reassigns `ρ` on a running context: under
the pairing a reassignment moves a declaration from one pair to another, and `d_n` and `p_n` are
written once with a fiber's entry (Lemma 59(5)), so a fiber whose realm turns at runtime is one
whose interface has changed, **a revision the Configuration paragraph carries**" (lines 2932–2935).
So the calculus-faithful realization of a realm change is `Loader.revise` — retire, deactivate,
O-Remove children before parent, reinsert with a fresh fiber at the new `(k, r)` pairs, which also
re-checks O-Insert's disjointness at those pairs. Lines 2960–2964 then license Algorithm 7
explicitly, but only at its endpoint: "the composite is held to its endpoint rather than to its
steps … and that endpoint is what the loader's shorter routes answer to, a new payload handed to a
component that reloads only on a material change, **a realm moved without reloading its provider**".
Three consequences the design takes on:

1. `patch_isolation` ships as the fast path and `revise` as the reference, and
   `test_patch_isolation_equals_revision` asserts the two reach `≃_K`-equal stores from the same
   starting state. Without that test the fast path is unjustified.
2. `patch_isolation` is **exempt from the per-step Lemma 59 conformance check**, and the conformance
   suite names the exemption rather than discovering it: the path rewrites `d_n`/`p_n` on a live
   fiber, which is precisely what Lemma 59(5) forbids, so a per-step check over it is specified to
   fail. The endpoint test above is what stands in its place.
3. Algorithm 7 Lines 6 and 8 write `entry.ctx[δ_k] ← fresh tag` and `entry.ctx[@@isolate] ← ρ'`
   **in place**, where Definition 25's `isolate` *derives* a new context. The port keeps both
   in-place writes — a derived context would not be the one the entry's fiber and its children
   already hold — and the seam they happen through is the one named mutator `Context.rewrite`,
   reached only through `Runtime.rewrite_context` (§1.10a, §1.10c), whose only three call sites are
   these two and §5.2.1's `metadata` change. Both are
   recorded as deviations of the same path, covered by the same exemption. **They are also why the
   realm, intercept and delimiter tables resolve through the parent chain rather than being copied
   at derivation** (§1.4): eq. 64 holds only because "a delimiter is written on a context and
   inherited by its descendants" (lines 3436–3437), so Line 6's tag and Line 8's `ρ'` must be
   visible to contexts *already* derived from the entry's, its fiber's children included. With
   copied tables they are not, `affected` misclassifies every existing descendant, and a nested
   entry's realm never moves at all — the mechanism removed rather than approximated.
   **`Context.rewrite` replaces an overlay rather than merging into it** (its one mutator takes
   whole tables), so the *caller* keeps the delimiter tags it has written: the loader holds its
   own copy per entry, because a second reassignment touching another key would otherwise drop
   the first one's tag, and the only other reader is `Context._tags`, which
   `under-exposed-access` forbids. One more consequence of Lines 6 and 8 being in-place writes,
   recorded here beside them.

**Algorithm 7 is not atomic against transitions in flight, and need not be.** Lines 13–14 move a
binding between realm slots and Line 18 notifies afterwards, so between the splice and the notify
every `fiber.target` in the registry is stale with respect to the store — the one place in the
system where the store changes without a notify (everywhere else `notify` and `refresh` are both
synchronous, so `fiber.target` is current at every await-free point). The ruling: L2–L8 and L10–L14
are each **one synchronous await-free block**, and L18's single batched `notify` — which the paper
already places *after* the splice — recomputes every affected fiber's target from the post-splice
store, so no fiber is left holding a target the store contradicts. What L18 cannot repair
synchronously is a `reload` **already in flight** that snapshotted `target0` before the splice and
resolves after it: its committed view then differs from `target0`, Line 17 diverts it, and it
re-resolves. That is one spurious reload cycle, visible in the trace and invisible at the endpoint,
which is all §4.4 Configuration (line 2960) and Theorem 80 claim. It is stated here and pinned by a
test rather than left to be discovered. **The window is wider than "between the splice and the
notify", and inherently so** (measured at the wave-6 integration): Line 8 writes `ρ'` *before* Line
9's transition, so the `notify` inside the entry's own unload (Algorithm 5 Line 25) compares
candidates against the **new** realm table and an old-realm dependent is not among them — which is
exactly why Algorithm 7 ends with its own batched notify "in place of the realm test of Algorithm
3". The drain still waits for that dependent, since it reads committed views and not the notify
(§11.15): Line 9 does not revert the provider while an old-realm dependent holds it, so
`patch_isolation` returns only once a reload in flight there has landed its step and unloaded.
Line 8 before Line 9 as printed, with a drain read off the new realm table, ran the provider's
inverses under an ACTIVE dependent, which is Theorem 70(2) false; the theorem wins.
`test_splice_against_a_transition_in_flight` asserts the wait, and that the dependent never
lands against the moved store.

`patch_isolation` awaits exactly once: the entry's own transition at Line 9, read per OD-12 as a
**full unload-then-reload** driven to completion. Everything else is synchronous and the order is
fixed:
`plan_isolation` computes every fresh tag and every `diff[k]` for all of `Δ` (Lines 4–7) **before**
`ρ'` is written (Line 8) and before the transition is driven; `plan_splice` and the single
`notify(ctx, Δ, affected)` run **after** it (Lines 10–18). A reassignment touching several keys is
therefore **one** transition and **one** notification round, not one per key. `affected` is passed
as `notify`'s `test` parameter, which is the same generalization Algorithm 3's own realm test is the
default of — one implementation, two call sites.

**Inside Lines 4–7 the order is Line 6 then Line 7, and `plan_isolation` being pure means the
caller drives it in two passes** (settled at wave 2; the contract is also written into
`plan_isolation`'s own docstring, because nothing in its signature carries it). Line 6 writes
`entry.ctx[δ_k] ← fresh tag`; Line 7 *then* reads `store[ρ(k)].fiber.ctx[δ_k]`, and because a
delimiter is inherited (eq. 64) a provider derived from the entry's context reads the tag Line 6
just wrote — which is the entire content of `d₁ = d₂`. A pure function cannot perform Line 6, so:
1. `plan_isolation(ρ, ρ', frozendict(), store, fresh)` decides `Δ` and draws one tag per key from
   `fresh`. Every `own` verdict in this patch is `False`, necessarily: before the write, a sibling
   entry inherits the same tag as the entry, so no pre-write comparison can separate them.
2. The shell performs Line 6 — `Runtime.rewrite_context(entry.ctx, tags={k: move.entry_tag})`, on
   the entry's context in place (§2.7(3)).
3. `plan_isolation(ρ, ρ', {k: move.entry_tag}, store, fresh)` again. Same `Δ`, same realms, the
   provider reads now post-write, and *this* patch is what Line 8's swap, `plan_splice` and
   `affected` run on. A caller that draws and writes the tags itself before a single call gets the
   same patch; what is forbidden is calling once with an empty `tags` and using that plan, which
   splices nothing and notifies nobody while `revise` works — the signature
   `test_patch_isolation_equals_revision` exists to catch.

**`plan_splice` may emit two splices into one destination realm, and the applier owns it.** Both
moves are tested against the *pre-splice* store, so if two keys of `Δ` move to one realm each
passes `move.new not in store` and a naive sequential apply lets the second clobber the first
(`Store` is keyed by realm alone, §1.2b). Algorithm 7 Lines 12–14 have exactly the same shape, so
this is not a defect in the plan: `Loader.patch_isolation` applies the whole tuple as **one**
read-modify-write and skips a move whose destination an earlier splice in the same batch has
filled, which is Line 12's `not store[s₂]` read against the store the splice is actually building.

**Under OD-12(a) the splice is *usually* a no-op, and §9.8 found the one shape that reaches it
with work to do** (this paragraph claimed it was *always* one, which §9.8 then contradicted
without revisiting it; corrected in §11, where the consequences of the claim being wrong are
recorded).  The shape is a provider that pins the realm it installs at — `ctx.isolate(k, s₁).set(k, v)` with `s₁` a realm it holds itself — so its reload reinstalls at `s₁` rather than at `ρ'`;
`pin_two` in the loader suite is it.  The argument below holds for every provider that does *not*
do that, which is why the applier is almost never live: `plan_splice`'s guard is
`d₁ = d₂ and store[s₁] and not store[s₂]`, and `d₁ = d₂` is `own`: the provider is the entry's own
fiber or a descendant of it. But Line 9 is a *full* unload-then-reload, which tears that fiber down
and awaits every descendant before the reload — so whenever `own` holds, `store[s₁]` has already
been emptied by the inverse that installed it, and the reload reinstalls at `s₂` against the `ρ'`
Line 8 already wrote. The one hole worth checking, a descendant whose unload is still in flight at
`plan_splice` time, is closed by that await; a descendant whose `ctx.use` callback has not run is
not a registered row and holds no binding. So for every provider but the pinning one `plan_splice` is
covered by U5's own tests and the applier by inspection. The pinning one is live code and is
tested through `Loader` at both endpoints — the reassignment's
(`test_splice_moves_the_binding_and_skips_a_filled_destination`) and the **subsequent
retirement's** (`test_a_spliced_binding_is_withdrawn_at_the_slot_it_moved_to` and
`test_a_dependent_of_a_spliced_binding_is_notified_when_it_goes`, §11): stopping at the first
is what let a spliced binding go un-withdrawn for two review passes.

**Algorithm 8** (`classify_modules`) and **Algorithm 9** (`dependencies`, `detect_stale`) are pure
and synchronous; nothing in either touches a task, a module or a file. The only shell they need is
`Resolver.imports`, which reads the live import graph (§1.13: a dynamically tracked graph, not a
static `ast` walk, because `get_dependencies`'s use must match what the running system actually
loaded). Two mechanical points carry into the Python realization: Algorithm 8 Line 9 iterates
`pending` while Lines 12, 16 and 19 mutate it, so each pass iterates a **snapshot**; and Line 19's
`else` branch grows the frontier without setting `progress ← true`, reproduced as written per OD-9.
Algorithm 9's `detect` runs its whole pass **to a fixpoint** (OD-10), which keeps Line 14's cascade
— the thing lines 3551–3552 say the mutation is for — while removing its dependence on enumeration
order.
Phase ordering is `classify` → `detect` → `reload`, once per batch of watcher events; how a batch is
formed (debounce, atomicity against an edit arriving mid-classification) is outside Algorithms 8–10
and belongs to whatever drives the watcher.

### 2.8 Algorithm 10's `dispose` must be awaited

Algorithm 10 Lines 5 and 10 write a bare `entry.fiber.dispose()` where Algorithm 5 Line 26 writes
`await fiber.dispose()`. The port awaits the old fiber's **full retire path** — the O-Retire closure
`ctx.use` installed, i.e. `target ← ⊥` then `unload`, through `Fiber.__await__` — before
instantiating the replacement. Calling the raw accumulator instead would skip three ordering
guarantees Theorem 70 is built from: L-Leave marking UNLOADING before any inverse is scheduled,
Line 25's dependent drain, and Line 28's discard-after-recovery. The missing `await` is
presentational economy (footnote 2 makes the same point about `create_task`), not licence to race.

### 2.9 When an inverse raises

The paper is silent (Algorithm 1 has no `try`), and **this is a host ruling, not a consequence of
Definition 17.** `lifo` runs **every** inverse in the `Chain` — in order, continuing past a raise —
collects the failures, and raises them as a `RecoveryFailed` group at the end. Holding the
accumulator as a tuple rather than a closure chain is what makes "continue past a raise"
expressible at all: a nested composite has no way to skip its own failed link.

**What the ruling costs, stated rather than argued away.** An earlier reading justified this by
Definition 17's per-iteration equation — "each step's witness is independent of every other
step's" — and that justification is wrong. Theorem 16 and Definition 17 give each inverse the state
*its own application* produced; skipping a failed inverse means every inverse behind it runs at a
state **no application produced**, which is precisely the hypothesis §1.3 says only Theorem 43's
unchecked independence could supply. So the inverses behind a failure run **outside Theorem 16's
guarantee**, and `RecoveryFailed` is what reports that it happened. The alternative — stop at the
first raising inverse — strands every inverse behind it with no report at all and leaves the fiber
holding bindings it can never withdraw, which breaks Corollary 69 outright and makes O-Remove's
`σ_n = ∅` premise unsatisfiable. Running them all and naming the breach is the lesser loss, and the
choice is the host's because the paper makes neither.

**A `CancelledError` is never collected.** `lifo` special-cases it: it runs the remaining inverses
and then **re-raises the cancellation** rather than putting it in the group, so a cancelled teardown
still completes and still propagates (OD-6, and `BaseExceptionGroup` would otherwise swallow a
cancellation into a value the awaiting task returns normally). The group is built with
`BaseExceptionGroup`, which is why §1.1 derives `RecoveryFailed` from it and not from
`ExceptionGroup` or `CordisError`. **When ordinary failures and a cancellation coincide in one
chain, `lifo` raises the bare `CancelledError` with the `RecoveryFailed` chained as its
`__cause__`** (settled at wave 2): the cancellation must reach the awaiting task as itself, and
§2.9's whole point is that the group *is* the report, so dropping either would give up something
this section argues for. One consequence `unload` should know rather than discover: its
`except RecoveryFailed` does **not** match on that path, so ordinary inverse failures that
coincided with a cancellation never reach `fiber.outcome` with origin `"recovery"` and the group
is diagnostic only. That is the right side of OD-6 — a cancellation is the host's, not a
component outcome — and the teardown was cancelled anyway. That holds only for a cancellation
the task was asked for. An inverse's own `CancelledError` is told apart by `unwind` and reported
as a failure (§11.22).

**Nothing in the port closes an abandoned effect iterator, and the design is not pretending
otherwise** (recorded at wave 2; it is a *gap*, not a ruling). If a composite is cancelled while
suspended inside `__anext__`, the async generator is left unclosed and CPython reports it at loop
shutdown. Neither `effects.lifo`/`composite` nor `engine.execute` calls `aclose()`, and the two
drive the same iterators, so closing it in one place only would be worse than closing it in
neither. Whoever owns teardown of a cancelled effect iterator (U8's `execute`, U10's `Fiber`)
should either close it in both places or state why not; note that `aclose()` on a generator
suspended at a `yield` runs its `finally` blocks, which is exactly the shape §4.2's catalogue
warns components away from, so the choice is not free of semantics.

`unload` catches `RecoveryFailed` by name, records it as the fiber's outcome **with origin
`"recovery"`** — so it does not withhold re-entry the way an iteration's raise does (§1.7's
`Origin`) — and still reaches a settled state: UNLOADING must be able to end (Theorem 73; §4.4 line
2893). A bad inverse therefore cannot strand the inverses behind it, and cannot permanently kill a
fiber whose environment is fine.

---

## 3. Module layout and import boundaries

```
src/cordis/
  errors.py       pure    the exception hierarchy
  keys.py         pure    Key, KeyEq, Realm, Uid, Monoid, Operation, Coeffect, Pair, NoTarget
  effects.py      pure    §3.1: Inverse, Effect, read_callback, Chain, fold, lifo, Accumulator,
                          compose_effects
  model.py        pure    the shared records (Store, Realms, Intercepts, Impl, FiberState, View,
                          Target, Candidate, Instantiation) and the three Protocols; NO behaviour
  coeffects.py    pure    §3.2's functions: realm_of, read, plan_set/plan_unset, derive_*, classify,
                          apply_operation (names no inverse and builds none)
  component.py    pure    Definition 48: Component, bind_config
  authoring.py    pure    @component, Deps, Dependency (§6.4)
  decisions.py    pure    Defs 49/53/54; Algs 3/5/6's decisions
  calculus.py     pure    §4.2's ten rules (nine plus L-Divert-Fail), §4.3's predicates, ≃/≃_K/≃_S
  trace.py        pure    §4.3's trace-level results: Trace, episodes, replay, transpose,
                          delete_episode, canonicalise, writes, table1
  composition.py  pure    Definition 81, §5.2.1's dispatch, Algorithm 7's plan, resolve_names
  modules.py      pure    Algorithms 8 and 9
  engine.py       shell   Algorithm 1
  fiber.py        shell   Fiber (Definition 49)
  context.py      shell   Context; Algorithms 2, 4, 6
  registry.py     shell   Runtime; Algorithms 3 and 5, the store, settle/idle/shutdown
  loader.py       shell   Entry -> fiber, Algorithm 7's shell, group, include, boot
  hmr.py          shell   Algorithm 10's shell, sys.modules
  inspection.py   shell   the read-only view
  testing.py      shell   drive
  __init__.py             re-exports only
  py.typed
```

Two chains, each with a pure bottom the gate proves imports nothing that owns a task:

```
errors <- keys <- effects <- model <- coeffects <- decisions <- calculus <- trace   the calculus
                                   <- component <- authoring
errors <- effects <- engine <- fiber  \
                     model <- context  >- registry <- loader <- hmr                 the runtime
                                                            <- inspection
keys <- model <- composition <- modules                                             the composition
```

**The shell is three files and `registry` is the only one with concrete edges to the other two**
(R-E). `fiber` and `context` sit side by side with no edge between them: a `Fiber` reaches its
runtime through `HostLike` and its context through `ContextLike`, and `Context.use` constructs no
`Fiber` because `HostLike.instantiate` does. That is what turns what would otherwise be one fat
module — the unit every reviewer of the three candidate designs named as the bottleneck — into three
separately ownable units, at no cost in fidelity and with **no `TYPE_CHECKING` import anywhere**
(the gate counts one as an edge).

### 3.1 `[tool.pypeeker.import-boundaries.allow]` (`root = "cordis"`, `strict = true`)

A module with no row fails the gate, so **all 20 rows land in wave 1**.

```toml
errors      = []
keys        = ["errors"]
effects     = ["errors"]
model       = ["effects", "errors", "keys"]
coeffects   = ["errors", "keys", "model"]
component   = ["effects", "errors", "keys"]
authoring   = ["component", "effects", "errors", "keys", "model"]
decisions   = ["coeffects", "effects", "errors", "keys", "model"]
calculus    = ["coeffects", "component", "decisions", "effects", "errors", "keys", "model"]
trace       = ["calculus", "decisions", "errors", "keys", "model"]
composition = ["coeffects", "errors", "keys", "model"]
modules     = ["composition", "errors", "keys"]
engine      = ["effects", "errors"]
fiber       = ["decisions", "effects", "errors", "keys", "model"]
context     = ["coeffects", "component", "decisions", "effects", "engine", "errors", "keys", "model"]
registry    = ["coeffects", "context", "decisions", "effects", "engine", "errors", "fiber", "keys", "model"]
loader      = ["component", "composition", "coeffects", "context", "decisions", "effects", "errors", "fiber", "keys", "model", "registry"]
hmr         = ["component", "composition", "errors", "keys", "loader", "model", "modules", "registry"]
inspection  = ["calculus", "coeffects", "decisions", "errors", "keys", "model", "registry"]
testing     = ["coeffects", "component", "effects", "engine", "errors", "keys", "model"]
```

`calculus` imports `decisions` rather than restating `target_view`/`relied`/`quiet`, so the
reference model and the shell cannot disagree about decision content — only about how the state is
threaded, which is what the conformance test checks. `trace` sits **above** `calculus` and holds
only what is stated over histories, so `calculus` stays a per-step relation.

Neither `fiber`, `context` nor `registry` imports `calculus` or `trace`: the shell checks O-Insert's
disjointness premise through `decisions.plan_insert` against its own registry, and the reference
model is for the invariants suite and `inspection`.

### 3.2 Purity budget — `[tool.pypeeker.no-impure-functions].exclude`

Everything gated is pure unless named here. **cordis's budget today is 24 entries** (counted in the
present `libs/cordis/pyproject.toml`); the list below is longer, and the growth is accounted for
rather than waved through: the quiescence barrier is three entries the present package hides inside
`_begin_transition`/`_end_transition`, the two `spawn` entry points plus
`spawn_transition.finished` are three more where there was a bare `create_task`, `lifo`/`advance` and the `Accumulator` methods are where the present fold was
pure-by-closure (and the RecursionError of §1.3 was the price of that purity), and the shell split
names three classes' methods where one module named loose functions. **Eleven of the twenty modules
have no entry at all** — `errors`, `keys`, `model`, `coeffects`, `authoring`, `decisions`,
`calculus`, `trace`, `composition`, `modules` and `inspection`. Adding a name is a design decision,
not a formality. **No count is quoted here**, deliberately: `scripts/arch-check` is the source, and a
number in this document is a number that goes stale the first time a unit adds an entry.

```toml
# Algorithm 1 and the effect algebra: performing the effect is the point
"cordis.effects:lifo",                    # the one place an inverse is applied
"cordis.effects:advance",                 # one step of either iterator shape
"cordis.effects:Accumulator.push",        # mutates its own cell
"cordis.effects:Accumulator.extend",
"cordis.effects:Accumulator.run",
"cordis.effects:Accumulator.reset",       # also bumps the epoch
"cordis.engine:execute",                  # drives the iterator; writes into the sink
"cordis.engine:arm",                      # the armed cell and the spawned task
"cordis.engine:arm.run", "cordis.engine:arm.recover",
"cordis.engine:arm.dispose",

# the shell, every decision it acts on living in cordis.decisions
"cordis.context:Context.effect",
"cordis.context:Context.rewrite",         # Alg 7 L6/L8 and §5.2.1's metadata: the ONE mutator
"cordis.registry:Runtime.rewrite_context",  # its only caller, so the rule is in the import graph
"cordis.context:Context.set", "cordis.context:Context.set.callback",
"cordis.context:Context.set.callback.undo",
"cordis.context:Context.use", "cordis.context:Context.use.callback",
"cordis.context:Context.use.callback.retire",
"cordis.fiber:Fiber.retire",
"cordis.registry:Runtime.instantiate",    # draws the uid, writes the registry
"cordis.registry:Runtime.remove",         # O-Remove: drops the row (no field written)
"cordis.registry:Runtime.notify",
"cordis.registry:Runtime.refresh", "cordis.registry:Runtime.divert",
"cordis.registry:Runtime.reload", "cordis.registry:Runtime.unload",
"cordis.registry:Runtime.spawn",          # the one task factory and the owned set
"cordis.registry:Runtime.spawn_transition",  # the same, plus the quiescence accounting
"cordis.registry:Runtime.spawn_transition.finished",  # the done-callback: the ONE decrement
"cordis.registry:Runtime.settle", "cordis.registry:Runtime.idle",
"cordis.registry:Runtime.shutdown",

# the loader and HMR: files, modules, tasks
"cordis.loader:read_tree",                # reads a configuration file; parse_tree is the pure half
"cordis.loader:Loader.apply",             # issues instantiations and retirements
"cordis.loader:Loader.patch_isolation",   # Algorithm 7's writes; plan_isolation is the pure half
"cordis.loader:Loader.apply_metadata",    # §5.2.1's in-place intercept write
"cordis.loader:Loader.apply_config",      # writes the entry's ConfigCell, calls update
"cordis.loader:Loader.disable", "cordis.loader:Loader.enable",
"cordis.loader:Loader.release_realm",     # the refcount reaching zero (lines 3430-3431)
"cordis.loader:Loader.revise",            # §4.4's retire/remove/reinsert composite
"cordis.component:ConfigCell.__init__",   # the one mutable cell component.py defines
"cordis.hmr:reload_modules",              # Algorithm 10's transaction
"cordis.hmr:invalidate_caches",           # writes sys.modules, parent attributes, linecache
"cordis.hmr:restore_caches",

# `include`'s external configuration: the only file/url read on the loader side.
# `group`'s own apply is pure (it calls ctx.use, which the analysis does not count), and
# `group`/`include` are `Component` *values*, so there is no `group.apply` qualname to name:
# the shipped functions are module-level and private (wave-6 integration, measured).
"cordis.loader:_source_text",             # path.read_text / urlopen; _tree_of is the pure half
"cordis.loader:_include_apply",           # transitively, through _source_text

# the test seam: revert applies the inverses it collected
"cordis.testing:Driven.revert",
```

`model.py` has no entry and can have none: it defines no function body at all, which is what makes
its purity a property of the file rather than of the budget.

`import-time-side-effects` keeps cordis's **zero** budget: no module builds anything at import, and
the uid allocator, the registry and the store are all `Runtime` instance fields.

`no-hidden-global-mutation` does **not** stay at zero, and the earlier claim that it would was
wrong. The rule has a `global_import_attribute_write` part, and its own docstring says that
"subscript stores through an attribute chain (`os.environ["X"] = v`) arrive here too: the binder
records them as attribute writes carrying receiver metadata" — so `sys.modules[name] = module` is a
finding under this rule, not only under `no-impure-functions`. The precedent is in this repository:
the root gate allows `extensions_cordis_plugin.worker:_Extensions.load` and `…unload` for exactly
this, putting a module in and out of `sys.modules`. U1 therefore writes a **two-entry** budget in
`libs/cordis/pyproject.toml`:

```toml
[tool.pypeeker.no-hidden-global-mutation]
# Algorithm 10's cache transaction: the only module-level state cordis touches is the
# interpreter's own import caches, evicted in Line 2 and restored in Line 8.
allow = ["cordis.hmr:invalidate_caches", "cordis.hmr:restore_caches"]
```

Those two are the whole budget: every other piece of state cordis owns is an instance field.

### 3.3 `[tool.pypeeker.over-exposed-module-symbol].allow`

```toml
# the two test-support modules. `cordis_catalogue` deliberately gets NO wildcard: its own module
# docstring makes it the one test-support file where an export nothing uses is a real finding,
# and that invariant is intact — a public name added to it with no in-repo use is still flagged
# (measured at wave 2 with a throwaway export). `ToyConfig` is named here as the one exception,
# because nothing a test does can clear it: `pypeeker refs` reports **zero** cross-file
# references to any catalogue export, through either `from libs.cordis.tests.cordis_catalogue
# import Name` or the `cordis_catalogue.Name` attribute form `conftest`'s fixtures use, while
# `from cordis.composition import Splice` resolves normally. Making it `_ToyConfig` instead is
# not available: the test modules must reach it (it is the only channel a catalogue component has
# to a test's `Ledger`), and `under-exposed-access` forbids a test reaching another module's
# `_name`. So this is a measured tooling limit, recorded as one, and scoped to one symbol.
"cordis_catalogue:ToyConfig",
"*test_*", "*test_*:*", "*conftest:*",
"cordis.authoring:component*",            # @overload declarations read as unused symbols
"cordis.loader:group", "cordis.loader:include",  # named by url in a configuration
"cordis.hmr:hmr",                         # ditto
"cordis.loader:Loader", "cordis.loader:Resolver", "cordis.loader:Booted",
"cordis.inspection:FiberInfo",            # reached through a value
"cordis.effects:IDENTITY", "cordis.effects:EMPTY",
# the paper's two preconditions nothing in the port raises: Context.get never fails (line 3330),
# and NotTotal belongs to X-4, which this phase does not build. Kept as documentation of
# Definition 20's `get` precondition and Definition 76; X-4 drops the second entry when it lands.
"cordis.errors:NotProvided", "cordis.errors:NotTotal",
"cordis.composition:NoProvider",          # `d₂`'s absent marker, read inside composition only
"cordis.model:FiberLike", "cordis.model:ContextLike", "cordis.model:HostLike",  # implemented, not called
"cordis.calculus:NINE",                   # named by the invariants suite only
"cordis.trace:Violation",
```

### 3.4 Other constraints honoured

- `init-reexport-only`: `__init__.py` defines nothing but `__all__`.
- `under-exposed-access` binds cordis's own tests too, so everything the invariants suite needs is
  public: Table 2 already makes `fiber.state`, `fiber.committed`, `fiber.target`, `fiber.uid`,
  `fiber.inject`, `fiber.dispose`, `fiber.inertia` and `ctx.registry` public, `fiber.outcome` and
  `fiber.failed` join them (R-G), and `calculus`/`trace` expose
  `State`/`Step`/`applicable`/`apply_step`/`store_equiv`/`Trace`/`replay` for the rest. **No test
  reads a `_name`** — in particular the §1.4 sharing rule is asserted through public behaviour
  (a `set` on a derived context is visible through the parent's `get` at the same realm; deriving
  leaves the parent's own resolution unchanged at every key; and a realm or tag written on an
  ancestor **after** a child was derived is visible from that child, which is Algorithm 7's whole
  mechanism), never by reaching for `ctx._store`, `ctx._realms` or `ctx._tags`. `Context.rewrite` is
  public for the same rule's sake — `registry.py` calls it, and a `_name` called across a module
  boundary is what this rule forbids — and `Runtime.rewrite_context` being its only caller is what
  keeps "loader-only" a fact about the import graph rather than a request in prose.
- `cordis-public-api` (root gate) permits `cordis`, `cordis.loader`, `cordis.composition`,
  `cordis.testing`. Everything a plugin needs is re-exported from `cordis/__init__.py`. No
  root-gate edit is proposed (OD-11). **`__init__.py` re-exports the author-and-bootstrap surface
  and nothing else** (64 names at wave 1: no internal of `composition`, `loader`, `testing`,
  `calculus`, `trace`, `modules` or `hmr`, each of which stays reachable by its own module path).
  That reading is what §3.3's allow list is *for* — it exists precisely for module-public names no
  re-export protects (`cordis.loader:Loader`, `cordis.calculus:NINE`, `cordis.trace:Violation`) —
  and it is why §1's "everything else below is internal to cordis" survives. **Widening the barrel
  mechanically clears `over-exposed-module-symbol` findings, which is exactly why no unit may widen
  it to reach a green** (§5.0's third bullet).
- Test file names are unique across the workspace, each prefixed `test_cordis_`.
- `venusian` leaves `dependencies`, and its mypy override leaves the root `pyproject.toml` **in the
  migration phase, not here**: the root file is outside the owner's `libs/cordis` scope, and an
  override matching a package nothing imports is inert. (Dropping the dependency does rewrite one
  `uv.lock` entry, which is unavoidable and likewise outside this scope.) **cordis
  becomes standard-library-only and stays that way** — which is why `include` parses JSON with
  `json.loads` and takes any other parser by injection rather than depending on PyYAML (§1.13).

---

## 4. Test plan

Files under `libs/cordis/tests/`, every name prefixed `test_cordis_` so pypeeker's
path-under-`tests/` module naming cannot merge it with another member's.

| file | covers |
|---|---|
| `test_cordis_keys.py` | `Key` equality by name, `Realm` identity, `Monoid`, `KeyEq`'s default, `Operation`/`Coeffect` shapes, `NoTarget`'s distinctness from `frozendict()` |
| `test_cordis_effects.py` | §3.1: Definitions 1–18, Theorems 4/7/10/11/13/14/15/16 |
| `test_cordis_engine.py` | Algorithm 1's shell: guard, LIFO, idempotence, in-flight await, lazy scheduling, cancellation, a raising inverse |
| `test_cordis_coeffects.py` | §3.2: Definitions 19–27, Algorithm 2's decisions, Definition 22 |
| `test_cordis_authoring.py` | `@component`, `Deps`/`Dependency` descriptors, `bind_config` |
| `test_cordis_inspection.py` | the read-only view; `quiet` agreeing with `calculus.quiet` |
| `test_cordis_independence.py` | §3.3–3.4: Lemmas 32/35/38/39/41, Definitions 42/44/46, Theorems 43/45/47 |
| `test_cordis_calculus.py` | §4.1–4.2: Definitions 48–57, the nine rules plus `L-Divert-Fail`, Definition 63, Theorem 64, Lemmas 59–62, the three nested equivalences |
| `test_cordis_trace.py` | §1.8b: `episodes`, `replay(skip=)`, `transpose`, `delete_episode`, `canonicalise`, `bound`, `writes` against `table1` |
| `test_cordis_decisions.py` | Definitions 53/54; Algorithms 3/5/6's decisions in isolation |
| `test_cordis_fiber.py` | Definition 49's fresh tuple, the monotone `retire`, the chain-following shielded `__await__`, the `failed` view |
| `test_cordis_context.py` | Algorithms 2/4/6's shell: `effect`, `get`, `set`, `isolate`, `intercept`, `use`, `ctx[key]`, the sharing rule |
| `test_cordis_lifecycle.py` | Algorithm 5's shell: states, inertia, chaining, drain, failure, revision, the §2.5a refinement map's positional claims |
| `test_cordis_ordering.py` | Theorems 70/71 against the live runtime |
| `test_cordis_invariants.py` | random histories: Theorems 64/68/70/71/73/80, Corollary 69, Lemmas 77/78/79, the hypothesis-negating cases, plus shell-vs-`calculus` conformance |
| `test_cordis_composition.py` | Definition 81, the five-way dispatch, the keyed child diff, Algorithm 7's plan |
| `test_cordis_loader.py` | entries → fibers, `group`, `include`, managed realms (Algorithm 7's shell), revision |
| `test_cordis_modules.py` | Algorithms 8/9 |
| `test_cordis_hmr.py` | Algorithm 10, `sys.modules`/parent-attribute/`linecache` invalidation, rollback |
| `test_cordis_testing.py` | `drive`, `step_through` |
| `conftest.py` | a `Ledger` counting acquire/release per component; `FakeHost`/`FakeFiber`/`FakeContext` (the three `model` Protocols); a **complete** `FakeResolver` (`load`/`imports` over two dicts — U1 ships it finished, not as a stub, because `conftest.py` is U1's alone under "no two later units touch one file" and U16's loader suite and U18's HMR suite both need a working one); the toy key set; a sync clock; and the three catalogue fixtures, each importing the catalogue **inside the fixture body** and **by its dotted name**: `from libs.cordis.tests import cordis_catalogue`. A bare `import cordis_catalogue` raises `ModuleNotFoundError` — verified against this repository's pytest configuration, where `--import-mode=importlib` adds no `sys.path` entry and there is no `pythonpath` setting — and the dotted form is why §5.0's mypy command needs `--explicit-package-bases` |
| `cordis_catalogue.py` | the toy components themselves, `@component`-decorated. **A separate module, not part of `conftest.py`, and owned by U4** — because a `@component`-decorated function at module scope would raise `NotImplementedError` against U1's stub, and a `conftest.py` that fails to import fails *collection for the whole suite*, from wave 1 until U4 lands. U1 creates it as a stub like every other file; U4 fills it, because U4 is the unit that makes `@component` real. It is a test-support module, so it carries no `test_` prefix and defines no test. |

**The catalogue is partitioned, because two §4.3 results exclude cases the others need.** Theorem 80
reads "let every component be total on its provision (Definition 76)", and §4.4 says outright
"**Confluence excludes failed fibers, and has to**: whether an iteration raises depends on the state
it meets, so one schedule may fail a fiber where another completes it" (lines 2915–2917). A
confluence fixture containing a failing or non-total component is therefore specified to fail for
reasons the paper disclaims. `conftest.py` exposes three fixtures over one component set:

- `CONFLUENT` — total, never-failing components only. The fixture for Theorem 80, Lemma 79 and
  `test_quiescent_equals_static_load`.
- `PARTIAL` — adds a conditionally-provisioning component (legal: line 3396 allows it). The fixture
  for Lemma 77's **negative** case and for X-4.
- `FAILING` — adds a component whose second iteration raises and one with a bad inverse. The fixture
  for the §4.4 Failure suite and §2.9, and for a confluence comparison restricted to the
  **non-failed** fibers, which is the strongest form the paper licenses.

### 4.1 Theorem → test matrix

**What the Lemma 32-41, Def 42-46 and Theorem 43-47 rows are.** Independence and commutativity are
hypotheses the component author supplies (Definition 46), and `src/` implements none of them: its
one reader of `Key.commutative` is `trace.transpose`. Those rows check the paper's definitions over
toy operations written in the test file, through `coeffects.apply_operation` and
`calculus.store_equiv`. They are not evidence that any shipped coeffect commutes. The brokers the
workspace declares commutative are checked where they live, in `cordis-helpers`'
`test_helpers_registry.py::test_registrations_revert_in_any_order_and_read_by_what_is_held` (every
order of registering and withdrawing), with what stays unchecked in §12.12.

| Paper | Claim | Test |
|---|---|---|
| Thm 4 | tracking changes no forward state | `test_cordis_effects.py::test_tracking_adds_no_detour` |
| Thm 7 | the accumulator recovers the initial state | `..._effects.py::test_accumulator_recovers_initial` |
| Thm 10 | `(𝔈Γ, ⋄)` is a monoid with unit `η` | `..._effects.py::test_effect_composition_is_a_monoid` |
| Thm 11 | `𝔈Γ*` is a submonoid; a two-sided inverse witnesses everywhere | `..._effects.py::test_witnessing_survives_composition` |
| Thm 13 | `effect` preserves `⋄` | `..._effects.py::test_effect_preserves_diamond` (the chain) and `..._ordering.py::test_two_effects_are_the_effect_of_their_composite` (`ctx.effect`) |
| Thm 14 | `pr₁ ∘ f' = f ∘ pr₁` | `..._effects.py::test_lift_preserves_forward_map` and `..._ordering.py::test_a_tracked_effect_does_what_the_untracked_one_does` |
| Thm 15 | state recovered exactly; accumulator restored iff `g ∘ f = id` | `..._effects.py::test_accumulator_restored_only_for_two_sided_inverse` |
| Thm 16 | reverse-order revert hands each inverse its own state | `..._effects.py::test_reverse_order_revert_is_exact` (the chain), `..._ordering.py::test_a_run_of_effects_reverts_in_exact_reverse_order` (`ctx.effect`) and `..._calculus.py::test_l_unload_applies_the_accumulator_newest_first` (the oracle) |
| Def 17/18, **R-A** | **LIFO**: `g_n` first, `g_1` last — the accumulator deliberately **mixes sync and awaitable inverses** against one ledger, so a `gather`-based unwind fails rather than passing by luck | `..._engine.py::test_recovery_is_lifo_not_fifo` |
| §1.3 | an accumulator of 2000 inverses applies every one of them (the closure-chain realization raises `RecursionError` here) | `..._effects.py::test_deep_accumulator_unwinds` |
| line 3296 | the drain sits ahead of the whole recovery, not inside one inverse | `..._lifecycle.py::test_unload_ordering` |
| Eq. 19 | the plain-function callback **and the plain `async def` callback** are degenerate one-step iterators: both go through the guarded loop, so a guard already false applies **neither** — nothing at all, for all four shapes. Since the wave-4 integration the guard is read once ahead of Line 2 (§2.1), so the `"value"` shape's body never runs and the `"coroutine"` shape's coroutine is not even built. This row read "what the false guard withholds there is the fold" while §2.1's own "Guard before every step" bullet claimed the strong form; the strong form is the one the port now has, because the weak one left an applied `"value"`-shape effect with its inverse dropped (OD-6) | `..._engine.py::test_plain_callback_is_one_shot_iterator` (the body never ran, chain empty) and `::test_coroutine_callback_consults_the_guard` (not even constructed) |
| §1.3 | all **four** `Shape`s drive: a sync generator is stepped with `next`, an async one with `anext`, and neither raises `TypeError` | `..._effects.py::test_read_callback_is_four_way` |
| Alg 1 L4 | guard false at entry ⇒ zero steps, `anext` never called | `..._engine.py::test_guard_false_at_entry_applies_nothing` |
| Alg 1 L6–7 | the terminal yield is folded in | `..._engine.py::test_terminal_yield_is_reverted` |
| Alg 1 L13 | `dispose` twice is a no-op | `..._engine.py::test_dispose_is_idempotent` |
| Alg 1 L14–15 | the flag flips before the await; no step during disposal | `..._engine.py::test_no_step_taken_while_disposing` |
| Alg 1 L15 | an in-flight step is awaited and its inverse included | `..._engine.py::test_dispose_awaits_effect_in_flight` |
| Alg 1 L17 | nesting composes LIFO with the flat sequence | `..._engine.py::test_nested_effect_composes_lifo` |
| Alg 1 L18 | the handle returns before the first step | `..._engine.py::test_effect_returns_before_first_step` |
| line 3101 | one engine, two guards | `..._engine.py::test_execute_is_generic_over_its_guard` |
| §4.4 | a raise keeps the partial accumulator and re-raises | `..._engine.py::test_raise_keeps_partial_accumulator` |
| §2.9 | a raising inverse does not strand the ones behind it | `..._engine.py::test_failing_inverse_runs_the_rest` |
| OD-6 | `CancelledError` **propagates** out of `execute` and the sink holds every inverse the completed iterations produced — so a cancellation at any point leaves the chain applicable; and `reload` never writes a `CancelledError` to `fiber.outcome`, so a cancelled fiber is not permanently un-re-enterable | `..._engine.py::test_cancellation_leaves_accumulator_complete` and `..._lifecycle.py::test_cancellation_is_not_an_outcome` |
| Alg 1 L17 + Alg 5 L16, §2.5 | **one creation-order LIFO chain**: `apply` yields a pool-closing inverse, then `ctx.effect(start_worker)`; teardown stops the worker **before** closing the pool, which the paper's two-cell realization reverses | `..._engine.py::test_nested_effect_composes_lifo` |
| unchecked witness | a wrong inverse raises nothing and leaves the wrong state | `..._engine.py::test_bad_inverse_is_not_detected` |
| Def 19/20 | `get` absent raises in the mediated path, `None` in `ctx.get`; `set` twice refuses with no mutation and no notify | `..._coeffects.py::test_preconditions` |
| Def 19/20, §2.2 | **the refusal reaches the caller**: a second `ctx.set` on a taken realm raises out of `set` itself, synchronously, with no task spawned and nothing unretrieved | `..._context.py::test_precondition_raises_to_the_caller` |
| Def 48, line 1663 | `ctx.set` at a key outside `p` raises `UndeclaredProvision`, so eq. 46's union stays a function | `..._context.py::test_set_within_provision` |
| §1.4 | **the sharing rule**, all three ways: a `set` on a derived context is visible through the parent at the same realm; deriving leaves the parent's own resolution unchanged at every key (a child **overrides only what it sets**); and a realm or tag written on an ancestor **after** a child was derived is visible from that child — eq. 64, which copy-on-derive tables would fail | `..._context.py::test_store_is_shared_tables_are_overlaid` |
| lines 3436–3437, eq. 64 | `Runtime.rewrite_context` on an entry's context reaches a context derived from it **before** the rewrite, so `affected` classifies existing descendants correctly and a nested entry's realm actually moves | `..._loader.py::test_delimiter_is_inherited_after_rewrite` |
| R-C, line 1829 | a dependent's `committed` entry and the store slot are the **same** `Impl`, so a provider's in-place mutation is read through | `..._context.py::test_read_goes_through_the_impl` |
| Alg 7 L7 | `store[ρ(k)].fiber.ctx` is reachable from a store slot with no registry lookup | `..._composition.py::test_impl_carries_its_provider` |
| Def 22 | `notify_d` is activating/deactivating/neutral exactly | `..._coeffects.py::test_classification_is_total` |
| Def 23 | discarding a derived context leaves the parent byte-identical | `..._context.py::test_derived_context_needs_no_inverse` |
| Def 24 | a key outside `dom(ρ)` resolves to its own realm | `..._coeffects.py::test_default_realm_is_the_keys_own_realm` (renamed at wave 2: the old name said `ρ(k) = k`, the `R ⊇ K` reading §1.4 rules against, while this row's statement and the assertion both read `key.own_realm`) |
| Def 25 | `isolate` twice reassigns, never refuses | `..._context.py::test_isolate_reassigns` |
| Def 26/27 | `intercept` merges associatively and right-biased | `..._context.py::test_intercept_merges_with_priority` |
| Def 23/25/27 | `isolate`/`intercept` register no effect and fire no notify | `..._context.py::test_derived_operations_are_silent` |
| Lemma 32 | `≈_𝒜` is the coarsest respected equivalence | `..._independence.py::test_coarsest_respected_equivalence` |
| Lemma 35 | respect is `f ≃_S f`, not reflexivity | `..._independence.py::test_respect_is_nontrivial` |
| Lemma 38 | `≃`-substitution is sound for Thms 7/16 | `..._independence.py::test_equivalence_substitution` |
| Lemma 39 | stage shape ⇒ `ℑΣ^S` at the keys named | `..._independence.py::test_stage_shape_fixes_S` |
| Lemma 41 | commutation settles on generators | `..._independence.py::test_generator_commutation_lifts` |
| Def 42 | independence is strictly stronger than `⋄`-commutation | `..._independence.py::test_independence_vs_diamond_commutation` |
| **Thm 43** | **every permutation** of the inverses reaches `γ₀` | `..._independence.py::test_reverts_reorder_for_all_permutations` |
| Def 44/46 | a fresh-id table key is commutative; an ordered chain is not | `..._independence.py::test_witnessed_and_unwitnessed_keys` |
| Thm 45 | distinct keys are independent unconditionally | `..._independence.py::test_distinct_keys_commute` |
| Thm 47 | disjointness + commutativity ⇒ independence | `..._independence.py::test_composability_of_mediated_iterators` |
| Def 48 | `d`, `p`, `e` fixed at entry; no binding outside `p` | `..._calculus.py::test_component_interface_is_immutable` |
| Def 49 | a fresh fiber is `⟨d,p,e,π,∅,⊥,Inactive⟩`, with `outcome=None`, `origin="none"` and an empty `Accumulator` at epoch 0 | `..._fiber.py::test_fresh_fiber_fields` |
| Def 50 | names are atoms, never computed or inspected | `..._calculus.py::test_names_are_opaque` |
| Eq. 46 vs 47 | `σ_γ` is ACTIVE-only; `σ_γ^S` is every fiber | `..._calculus.py::test_two_projections_differ_on_a_reloading_fiber` |
| **Def 53**, **R-H** | `target_view` is ⊥ iff **retired** or some key lacks an ACTIVE provider — it takes **no `failed` parameter**, so a failed fiber's target is still recomputed (R-H; Table 2's "with its target set to ⊥" at line 3031 is the named deviation) | `..._decisions.py::test_target_view` |
| **R-D** | `inject = {}` gives a real, falsy target, not ⊥ | `..._decisions.py::test_empty_inject_is_not_bottom` |
| Def 53 | provider identity, not value: an equal-valued replacement still reloads dependents | `..._lifecycle.py::test_equal_value_new_provider_reloads` |
| line 3277 + line 1829 | a self-overwrite fires no reload **and** the dependent's next read sees the new value | `..._lifecycle.py::test_self_overwrite_is_silent_but_visible` |
| Eq. 49 + §4.4 | `quiet` admits a failed fiber, keyed on its outcome and not on a state tag | `..._decisions.py::test_quiet_admits_failed` |
| **R-G** | a failed fiber's `θ` is `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, so `applicable("O-Remove")` accepts it and `vestigial` sees it | `..._calculus.py::test_failed_fiber_is_removable` |
| **R-G** | `decide_refresh` on a failed fiber **records** the new target and spawns nothing, in both directions | `..._decisions.py::test_failed_fiber_records_but_never_re_enters` |
| Def 54 | `relied` reads installed fibers' **committed** views | `..._decisions.py::test_relied_reads_committed_not_target` |
| line 1899/1902 | `relied` and `relied_coarse` **agree** over random registries under single-source — computable at all only because `Reliance` carries `inject` and `relied_coarse` is given the fiber's `provide` and realms | `..._decisions.py::test_relied_coarse_agrees` |
| **O-Remove** | `Runtime.remove` enforces all four premises and **drops the row**, after which the uid is out of use because the allocator is monotone (§11 — no field is written); and the registry does not grow across repeated `revise` of one entry | `..._lifecycle.py::test_remove_premises` (the four premises, and "no later fiber answers to it") and `::test_revision_does_not_leak_rows` |
| Lemma 62(2) | a retired, un-removed row's provision claim **blocks** an O-Insert at its keys, so `revise` and HMR's swap must remove before reinserting — asserted as the reason `remove` exists | `..._loader.py::test_revise_reinserts_at_the_same_keys` |
| Def 52, Lemma 62(2) | a creator's next episode waits for a provision anywhere beneath an old child, one that claims nothing itself included | `..._lifecycle.py::test_a_reload_waits_for_a_provision_beneath_a_child_that_claims_nothing` |
| Def 52, lines 2956–2957 | the `use` inverse writes `τ`: a retired child **does not reactivate** when its declared keys reappear | `..._lifecycle.py::test_retired_child_does_not_reactivate` |
| O-Insert, line 2117 / Lemma 62(2) | a fiber **retired between its `use` and its armed callback is never inserted** — no row, no claim, no `refresh`, no inverse — and the retirement test comes **ahead** of O-Insert's premise, so a fiber whose freed `(key, realm)` the window handed on skips in silence instead of raising into §4.4's Failure route (§2.4, wave 7) | `..._context.py::test_a_fiber_retired_before_its_own_o_insert_is_never_inserted` and `::test_the_retirement_test_precedes_o_inserts_premise`, with the endpoint at `..._hmr.py::test_rollback_reinstalls_the_provision_of_an_entry_that_swapped` |
| Alg 5 L13 | `reload` is given the decided target, so a ⊥-to-⊥ rewrite in the spawn window cannot pass the guard; a `resolve` of `None` lands INACTIVE **without running `apply`**, and the next notify re-begins it | `..._lifecycle.py::test_unresolved_reload_takes_no_l_begin` |
| Thm 73(2) | a dependent's drain raising, and a cancelled dependent transition, both still let `unload` reach a settled state: `inertia` is cleared and `settle()` returns | `..._lifecycle.py::test_unload_survives_a_failing_drain` |
| §1.10c | quiescence is the **fiber-level transition**: `settle()` returns with an armed effect iterator still looping, and `Inspection.quiet()` agrees with it; a suite needing store stability awaits `idle()` | `..._lifecycle.py::test_settle_counts_transitions_only` |
| OD-7, §1.3 | the accumulator **epoch**: a push carrying a closed episode's epoch raises `DeadContext`. Its realizations are `Accumulator.push` and **`execute`'s `epoch=`**, which `reload` passes, so a load's own iteration cannot push onto the next episode. `arm` carries no epoch channel: `ctx.effect` refuses on the *state* alone, and `test_stale_episode_cannot_install` is that refusal, raised by `Context.effect` before `arm`, naming the fiber. **A task left over from a closed episode that calls `ctx.effect` or `ctx.set` once the fiber is LOADING or ACTIVE again is accepted** and recorded in the new episode (the OD-7 row of §6) | `..._effects.py::test_accumulator_push_with_a_stale_epoch_raises_dead_context`, `..._engine.py::test_stale_epoch_push_refuses_and_propagates` and `..._context.py::test_stale_episode_cannot_install` |
| §2.1 | a raise from an armed `ctx.effect` callback reaches §4.4's Failure route **at the raise** — the fiber carries the outcome and `inspection` shows it, rather than the error surfacing at teardown | `..._lifecycle.py::test_armed_effect_raise_fails_the_fiber` |
| §2.1 | `dispose()` from two callers concurrently: the second returns only once the inverses have **run**, and a cancelled first caller does not strand them | `..._engine.py::test_dispose_completion_is_shared` |
| §2.9 | `lifo` re-raises a `CancelledError` from an inverse rather than collecting it into the group, and still runs the inverses behind it; the ordinary failures it collected are chained as the cancellation's `__cause__` | `..._effects.py::test_cancelled_inverse_propagates_after_the_rest` (moved here at wave 2: this row's own property is `lifo`'s, `lifo` is U2's function, and `engine.execute` re-raises its loop's cancellation without routing it through `lifo`, so the property is only checkable in the effects suite. A same-named test under `..._engine.py` would be a different property — `execute`'s own cancellation — not a duplicate) |
| §1.7 `Origin` | a `"recovery"` outcome does **not** withhold re-entry: a fiber whose inverse raised re-enters when its target returns, while one whose iteration raised does not | `..._decisions.py::test_recovery_failure_does_not_withhold_re_entry` |
| lines 3430–3431 | a shared realm is **released** when the last entry naming it goes away, and its store slot is empty at release | `..._loader.py::test_shared_realm_is_reclaimed` |
| Alg 7 L7/L12 | `provider_tag` is `NoProvider` when the old realm slot is unbound, and `plan_splice`/`affected` then treat the provider as not satisfying `own` | `..._composition.py::test_absent_provider_tag` |
| §5.2.1 `metadata` | `apply_metadata` causes **no transition and no notify**, and the new metadata is read by a context derived before the change | `..._loader.py::test_metadata_is_in_place` |
| §5.2.1 `config` | a component declaring `update` that reports "no material change" is **not reloaded** (the fiber's uid is unchanged); one reporting a material change, and one declaring no hook at all, both go through `revise`, and all three reach the same endpoint as `revise` | `..._loader.py::test_config_update_endpoint_equals_revision` |
| §5.2.1 `disabled` | `disable` is an O-Retire and unloads the fiber; `enable` reloads it **as a fresh fiber with a new uid**, never by un-retiring | `..._loader.py::test_disable_then_enable` |
| O-Insert | refuses a duplicate name, a missing parent, an overlapping provision | `..._calculus.py::test_o_insert_premises` |
| O-Insert | `plan_insert` quantifies over the whole registry, INACTIVE and UNLOADING fibers included | `..._decisions.py::test_plan_insert_ignores_lifecycle_state` |
| Alg 5 L19/L25 | `provided` is `dom(σ_n)`, so a key a conditional provision never installed is not drained on | `..._decisions.py::test_provided_is_dynamic` |
| O-Retire | unconditional; writes `τ` alone; monotone | `..._calculus.py::test_o_retire_is_unconditional_and_monotone` |
| O-Remove | refuses unless retired, INACTIVE, empty-tabled and childless | `..._calculus.py::test_o_remove_premises` |
| Def 52 | an instantiation's inverse is O-Retire, never O-Remove | `..._calculus.py::test_instantiation_inverse_is_retire` |
| L-Begin | only from INACTIVE, only with a non-⊥ target; `ω` = that target | `..._calculus.py::test_l_begin` |
| L-Iter/L-Finish | refused once `target ≠ ω`; accumulate LIFO | `..._calculus.py::test_forward_steps_are_guarded` |
| L-Divert | only from Reloading, only on `target ≠ ω`, keeps the **old** `ω`; both alternatives | `..._calculus.py::test_l_divert_alternatives` |
| L-Leave | changes the tag alone, and the table leaves `σ_γ` at once | `..._calculus.py::test_l_leave_is_decision_only` |
| L-Unload | refused while relied upon; the only rule that applies an accumulator | `..._calculus.py::test_l_unload_guard` |
| Lemma 57 | the stage grammar is confined to `n` | `..._calculus.py::test_confinement_from_stage_grammar` |
| Def 58 | `Ψ^t`/`edit^t` are functions of `(step, γ)` alone | `..._invariants.py::test_step_factorization` |
| Lemma 59(1–5) | the five per-step invariants, checked **mechanically** as `writes(γ^t, γ^{t+1}) ⊆ table1(rule)` after every step | `..._trace.py::test_writes_match_table1` and `..._invariants.py::test_per_step_invariants` |
| §1.8 | `L-Divert-Fail` is an ordinary `Step`: `replay`, `transpose` and `delete_episode` treat it like any other, and `NINE` excludes it from Lemma 59/Theorem 64 | `..._trace.py::test_failure_is_a_skippable_step` |
| Def 33, lines 2416–2419 | `≃ ⟹ ≃_K ⟹ ≃_S` are each **strictly** nested and all **strictly coarser than `==`**: a monotone allocator's store is `≃_K`-equal and `==`-unequal after a round trip | `..._calculus.py::test_equivalences_are_strictly_nested` |
| Lemma 60 | `≃`-invariance of applicability and outcome | `..._invariants.py::test_equivalence_invariance` |
| Lemma 61 | equivariance under a uid bijection | `..._invariants.py::test_uid_renaming_commutes` |
| Lemma 62 | a vestigial entry is invisible | `..._invariants.py::test_vestigial_entry_is_invisible` |
| Def 63 / **Thm 64** | well-formedness after **every** step | `..._invariants.py::test_preservation` |
| Def 65 / Lemma 66 | pairwise independence is free given commutativity + single-source; a pair that is not entangled still needs its shared operation keys commutative (Theorem 47). No component performs an operation, so over a captured history this holds vacuously | `..._invariants.py::test_independence_is_free` |
| Lemma 67 | a relied-upon provider's table cannot move: sampled every turn across the retire-only route. A provider that withdraws its own binding mid-episode moves the table itself, and is still not reverted past it (§11.15) | `..._ordering.py::test_provider_table_frozen_while_relied_upon` |
| **Thm 68** | `dispose` at `γ^u` `≃_K` the other fibers' state maps applied to `γ^b`, at every window of every non-instantiating fiber; and the **live** store after each recovery is that state (keys of a fiber still mid-recovery left out, the history's L-Unload being atomic) | `..._invariants.py::test_recovery_exactness` |
| **Cor 69** | after L-Unload the fiber's table is empty | `..._invariants.py::test_terminal_recovery_empties_the_table` |
| **Thm 70** | no L-Begin without satisfaction; the provider's episode strictly brackets the dependent's, and the key stays bound throughout, on the retire route; the withdrawn, spliced, re-realmed and cancelled routes are §11.15's rows | `..._ordering.py::test_ordering` |
| Thm 70 | a consumer can read the withdrawing key throughout its own teardown | `..._ordering.py::test_dependency_readable_during_teardown` |
| Thm 70(2), §10.1 | the guard on L-Unload holds for a dependent of a provision the provider installed at a realm of **its own** choosing (`ctx.isolate(k, r).set(k, v)`): Line 25 drains it before Line 26 runs. Driven on the route where the binding is present at unload; the others are §11.15's | `..._lifecycle.py::test_line_25_drains_the_dependents_of_a_self_isolated_binding` |
| Thm 70(2), §11.15 | L-Unload waits for every installed fiber that names the provider: a withdrawn binding (dependent ACTIVE or LOADING), a dependent cancelled in its `apply`, a spliced binding, a reassigned realm | `..._ordering.py::test_a_provider_that_withdrew_in_episode_waits_for_its_dependents`, `::test_a_withdrawn_binding_still_holds_its_provider_for_a_loading_dependent`, `::test_a_dependent_cancelled_in_apply_is_still_waited_for`; `..._loader.py::test_a_spliced_bindings_provider_waits_for_its_dependents`, `::test_a_reassigned_provider_waits_for_the_old_realms_dependents` |
| Thm 16, §11.16 | what `ctx.effect` does and what the caller does next revert in the reverse of their application, in all four callback shapes | `..._ordering.py::test_an_effect_and_the_code_after_it_revert_in_the_reverse_of_their_application` |
| Thm 70, Thm 16, §11.17 | `shutdown` past its grace cancels a load and nothing that is reverting | `..._ordering.py::test_shutdown_past_its_grace_keeps_the_order_of_a_teardown`, `::test_shutdown_cancels_a_load_that_never_returns_and_keeps_the_order` |
| Thm 73(1), §10.1 | Line 19 activates such a dependent rather than leaving it INACTIVE with a satisfied environment and the composition quiet | `..._lifecycle.py::test_line_19_notifies_at_the_realm_the_binding_sits_at` |
| Thm 73(2), §10.2/§10.3 | Line 25's drain never awaits the transition it runs in (a fiber declaring a key it also provides), and a cancellation out of the drain still runs Line 26 | `..._lifecycle.py::test_a_fiber_is_not_its_own_dependent` and `::test_a_cancelled_drain_still_runs_the_inverses` |
| **Thm 71** | LOADING is one contiguous, never-re-entered initial span against one fixed `ω`; exactly two exits; eq. 58 read off the runtime at each iteration | `..._ordering.py::test_resolution_coherence`, `..._invariants.py::test_resolution_coherence_over_histories` and, for the oracle's premise, `..._calculus.py::test_forward_steps_are_guarded` |
| Def 72 | `≺` acyclicity is an assumption; `acyclic` finds the cycle | `..._calculus.py::test_precedence_acyclicity` |
| **Thm 73(1)** | `¬quiet` ⇒ some lifecycle rule applies; the walk never revisits | `..._invariants.py::test_no_deadlock` |
| **Thm 73(2)** | every maximal lifecycle sequence quiesces within `(K+3)(V(n)+1)` per fiber | `..._invariants.py::test_termination` |
| **Thm 73(2), negative** | the hypotheses are **load-bearing**: an unbounded self-instantiating component does *not* quiesce, so the bound depends on `len(e_n) ≤ K` and finite `N` rather than holding for free | `..._invariants.py::test_assumption_is_load_bearing` |
| **Def 46, negative** | the commutativity witness **discriminates**: a fresh-id table key is accepted as commutative and an ordered-chain key is rejected | `..._independence.py::test_commutativity_witness_discriminates` |
| **§6.1, negative** | compensations compose LIFO while carrying **no** independence claim, so Theorem 43's hypothesis is not implied by composition | `..._effects.py::test_compensation_carries_no_independence` |
| **§6.6, negative** | key collision is **real**: two unrelated components naming the same key link, which only a nominal `Key` can express and which §6.6 says the model does not prevent | `..._keys.py::test_key_collision_is_real` |
| Def 74 / Lemma 75 | `⊲` is well-founded; support has one solution from `(τ,π,d,p)` | `..._calculus.py::test_support_set` |
| Def 76 / Lemma 77 | support = ACTIVE at quiescence **iff** every component is total | `..._invariants.py::test_support_equals_active` and `::test_partial_provision_breaks_it` |
| Lemma 78 | adjacent independent cross-fiber steps transpose — through `trace.transpose` | `..._invariants.py::test_transposition` |
| Lemma 79 | deleting a closed episode preserves the final store up to `≃_K` — through `trace.delete_episode`, over the **`CONFLUENT`** catalogue, as the lemma's totality hypothesis requires | `..._invariants.py::test_episode_deletion` |
| **Thm 80** | same orchestration inputs, any interleaving ⇒ `≃_K` final stores, up to a uid renaming — over the **`CONFLUENT`** catalogue, because "confluence excludes failed fibers, and has to" (line 2915); with a provider retired and replaced and a consumer retired, over seeded schedules | `..._invariants.py::test_confluence` (the load) and `::test_confluence_over_retirement_and_replacement` |
| **Thm 80, scoped** | over `FAILING`, the two schedules agree on every **non-failed** fiber and may differ only in a failed fiber's lifecycle state, "and by Corollary 69, in nothing else" (line 2917) | `..._invariants.py::test_confluence_excludes_failed_fibers` |
| **§4.3.5 headline** | a run that quiesces `≃_K` the from-scratch static load of the components that ended ACTIVE | `..._invariants.py::test_quiescent_equals_static_load` |
| §4.4 Failure | the fiber settles `INACTIVE` carrying the error, nothing installed, siblings unaffected, no retry; `inspection` labels it FAILED and `revise` is its only exit | `..._lifecycle.py::test_failure` |
| §4.4 Config | the revision composite's endpoint equals a from-scratch load; the uid is fresh | `..._loader.py::test_revision_endpoint` |
| §4.4 Isolation | disjointness is per realm; two realms provide one key independently | `..._context.py::test_provision_disjointness_is_per_realm` |
| Alg 3 L5 | `candidates` takes its `test` as a **required** argument, and `decisions.realm_test(origin)` built from the *notifying* context's realms is what drops a declarer resolving the key in another realm; one refresh per fiber per round | `..._decisions.py::test_candidates` and `::test_realm_test_reads_the_notifier` |
| Alg 4 | one effect on the parent; retiring the parent cascades | `..._lifecycle.py::test_instantiation_cascades` |
| Alg 5 L3/L5 | `refresh` idempotent; inertial `refresh` records the target and spawns nothing | `..._lifecycle.py::test_refresh_idempotence_and_inertia` |
| Alg 5 L13–14 | no await between the snapshot and the commit | `..._lifecycle.py::test_commit_is_synchronous_with_the_snapshot` |
| Alg 5 L25–28 | drain → recover → reset → discard, in that order, in every trace | `..._lifecycle.py::test_unload_ordering` |
| Alg 5 L22/33 | reload→unload and unload→reload chain with no idle tick | `..._lifecycle.py::test_inertial_chaining` |
| `Fiber.__await__` | awaiting a chaining fiber does not return mid-reload | `..._lifecycle.py::test_await_follows_the_chain` |
| Alg 6 | `UNDECLARED_ACCESS` only at the root; `INACTIVE_ACCESS` for declared-uncommitted; otherwise the nearest committed value | `..._decisions.py::test_resolve_access` |
| line 3330 | `ctx.get` never raises where `ctx[key]` does | `..._context.py::test_get_never_fails` |
| §2.6 | an `UndeclaredAccess` raised inside `apply` routes through §4.4's path to `INACTIVE` with that error as the outcome, siblings unaffected, and appears in the trace as an `L-Divert-Fail` step | `..._lifecycle.py::test_access_error_is_a_failure` |
| Def 81 | all six fields; the support set reads only four of them | `..._composition.py::test_entry_is_a_faithful_specification` |
| §5.2.1 | the five-way dispatch, in order; `intercept` causes no transition | `..._composition.py::test_reconcile_dispatch` |
| §5.2.1 | a `group`'s config update is a keyed diff over child ids, recursing | `..._composition.py::test_group_keyed_diff` |
| §5.2.1 | reordering a child list causes zero transitions | `..._loader.py::test_reorder_is_inert` |
| Alg 7 | own-agreeing dependents keep their visibility; own-separated ones flip | `..._loader.py::test_patch_isolation_visibility` |
| Alg 7 L10–14 | the binding moves exactly when the provider satisfies `own` | `..._composition.py::test_splice_condition` |
| Alg 7 | `isolate: true` keeps its binding across a move between groups | `..._loader.py::test_local_realm_travels` |
| Alg 7 | one transition and one notify per reassignment, however many keys | `..._loader.py::test_one_round_per_reassignment` |
| Alg 8 | **given disjoint `stashed`/`externals`:** `accepted ∩ declined = ∅`; `stashed ⊆ accepted`; `externals ⊆ declined` | `..._modules.py::test_classification_invariants` |
| | the premise is not decoration (settled at wave 2): Algorithm 8 seeds `accepted ← stashed` and `declined ← externals` and takes no intersection, so a url in both inputs lands in both outputs, which `test_classify_modules_url_in_both_inputs_lands_in_both` pins as a documented precondition rather than a guard. What a **changed external file** means is a Phase 0 decision nothing in Algorithms 8–10 makes; the paper's answer is that it "triggers a full restart", and that belongs to whatever drives the watcher, beside batch formation (§2.7). | |
| Alg 8 | in an acyclic graph `accepted == stashed`; a cycle back into stashed grows it | `..._modules.py::test_accepted_growth` |
| Alg 9 | `declined` is a hard boundary; no module visited twice | `..._modules.py::test_dependency_walk` |
| OD-10 | shuffling `entries` never changes `stale_entries` **and** the cascade is preserved: two entries sharing an unchanged helper `S`, only one of whose trees reaches a changed module, come out **both** stale | `..._modules.py::test_detect_is_order_independent` and `::test_detect_cascades_to_a_fixpoint` |
| Alg 7, §2.7 | `patch_isolation` and `revise` reach `≃_K`-equal stores from the same state — the only thing that licenses the shorter route (lines 2960–2964) | `..._loader.py::test_patch_isolation_equals_revision` |
| §2.7 | a reload in flight across the splice diverts and re-resolves rather than landing against a store it never targeted | `..._loader.py::test_splice_against_a_transition_in_flight` |
| Alg 10 | on any failure every accepted module is `is`-identical to its pre-call object and every stale entry is rebuilt from it — "the previous component **whose cache was just restored**" (line 3578), which since the wave-7 edit to §1.14's `Backup` row is the only reading the port has: the rebuild re-resolves the url through the `sys.modules` entries `restore_caches` put back, there being no component map in `Backup` | `..._hmr.py::test_transaction_rolls_back` |
| Alg 10, line 3578 | **the rollback of an entry that already swapped** reinstalls its provision, which needs §2.4's retirement test: without it the armed-but-unregistered replacement inserts a vestigial row whose claim blocks the reinsertion | `..._hmr.py::test_rollback_reinstalls_the_provision_of_an_entry_that_swapped` |
| §5.2.2, Alg 9-10 | a module that declares its own `Key` reloads, whichever of the stale entries is swapped first, and so does an edit that evicts an unchanged keys module; after a rollback the corrected version loads; a live fiber left on the old `Key` refuses the new one (§11.28) | `..._hmr.py::test_a_module_that_declares_its_own_key_reloads`, `::test_editing_only_a_helper_reloads_past_an_unchanged_keys_module`, `::test_a_rolled_back_key_module_can_be_reloaded_once_fixed`, `::test_a_reload_that_would_split_a_live_key_is_refused`, `::test_a_key_no_live_entry_declares_may_be_replaced` |
| Alg 10, lines 3576-3579 | a rolled-back group child stays its group's, and a disabled group's child is not brought up (§11.29) | `..._hmr.py::test_a_rolled_back_group_child_stays_its_groups`, `::test_a_disabled_groups_child_is_not_brought_up_by_a_reload` |
| Alg 10 Lines 2, 8 | a name a package re-exports over its submodule is left as the package bound it, applied, rolled back or deleted (§11.30) | `..._hmr.py::test_a_reload_leaves_a_re_exported_name_as_the_package_bound_it`, `::test_restoring_the_caches_restores_a_re_exported_name` |
| Alg 10 Line 12 | the recovery arm is **total over the batch** and re-raises the *original* error, with the rollback's own failures chained as a `RecoveryFailed` `__cause__` (§2.9's shape) | `..._hmr.py::test_a_failing_rollback_still_rebuilds_the_rest_and_reports_the_reload` |
| Alg 10 | a reloaded entry's fiber has a different uid | `..._hmr.py::test_fresh_uid_after_reload` |
| §5.2.2 | no accept boundary: every context-mediated effect is reverted and reinstalled | `..._hmr.py::test_no_accept_boundaries_needed` |
| footnote 3 | submodules, parent attributes and `linecache` are all invalidated | `..._hmr.py::test_cache_invalidation_is_complete` |
| §6.5 | a direct mutual dependency leaves both fibers non-ACTIVE forever with no error; a third provider frees the satisfiable one | `..._lifecycle.py::test_cycle_is_silently_inactive` |
| Alg 4 L5–6 | retiring a parent while a child is **already mid-unload** applies the child's accumulator **once**, and `fiber.inertia` is never overwritten by a second task | `..._lifecycle.py::test_retire_does_not_double_unload` |
| Alg 1 L13/§2.1 | `dispose()` called from inside its own callback raises `ReentrantDispose` instead of deadlocking | `..._engine.py::test_reentrant_dispose_raises` |
| `Fiber.__await__` | cancelling one waiter leaves the transition and every other waiter alive (the shield) | `..._fiber.py::test_cancelled_waiter_does_not_kill_the_transition` |
| §1.10c | the lifecycle spawns through `Runtime.spawn` only; a failing transition leaves its siblings running, which a `TaskGroup` would not | `..._lifecycle.py::test_sibling_survives_a_failure` |
| X-1 → core | `settle()` is exact: it returns only at a `quiet` state, including when a transition ends by starting another | `..._lifecycle.py::test_settle_is_exact` |
| conformance | the shell's observable trace is an admissible `calculus` history, and quiesces where `calculus` does. **`patch_isolation` is exempt** (§2.7) and the exemption is asserted by name, so removing it is a visible change | `..._invariants.py::test_shell_conforms_to_the_calculus` |

### 4.2 The random-history suite

`test_cordis_invariants.py` is the centre of the plan. Shape, carried over from the present
suite's technique and re-pointed at the paper's own definitions:

1. the **partitioned** catalogue of §4 over a small key set — pure consumers, pure providers,
   chains, a diamond, a self-instantiating parent, a provider whose key is witnessed-commutative (a
   fresh-id table), a key whose `≃_k` forgets a monotone counter, a non-total provider, a failing
   component, and a deliberate `≺` cycle. **Which fixture a property runs against is part of the
   property**: `CONFLUENT` for Theorem 80 and Lemma 79, `PARTIAL` for Lemma 77's negative case,
   `FAILING` for the failure suite and for confluence restricted to non-failed fibers, and
   **`CYCLE`** — the fourth partition, added at wave 2 with the `cycle` fixture — for §6.5's
   "permanently inactive" and for X-3. Three of those ten need a key a plain `Key(name)` cannot
   express, so `conftest.TOY_KEYS` carries four more beyond the original five: `IDS`
   (`commutative=True`, Definition 46's witness declared, since the port cannot check it — paper
   line 1461), `COUNTER` (a custom `eq`, the `≃_k` that "forgets a monotone counter", lines
   2416–2419), and `LEFT`/`RIGHT` for the cycle, which needs two keys no other partition claims
   because two fibers claiming one key at one realm raises `ProvisionConflict` before either is
   inserted. **Neither Theorem 73 nor Theorem 80 is assertable over `CYCLE`**: Definition 72's
   acyclicity is a *hypothesis* of both, so a cycle removes the guarantee rather than falsifying
   it, and what the fixture is for is the behaviour §6.5 fixes — the involved fibers stay INACTIVE
   for ever with no error anywhere, and the rest of the composition reaches `quiet` around them;
2. a `Ledger` counting acquire/release per component, so a leaked inverse is observable;
3. a seeded random sequence of **orchestration inputs only** (`use` / `retire` / entry edits) —
   the inputs Theorem 80 fixes — with lifecycle steps interleaved by a randomized scheduler;
4. `check()` after every `settle()` point, and once more after everything retires:
   well-formedness (Thm 64), `writes ⊆ table1(rule)` per step (Lemma 59), the ledger balanced
   (Cor 69), `quiet`. **`settle()` alone does not guarantee store stability** — quiescence is the
   fiber-level transition and an armed `ctx.effect` iterator is deliberately not counted (§1.10c) —
   so every `check()` that reads the store or the ledger is preceded by `await runtime.idle()` as
   well. The suite states this in its docstring, because a reader who assumes `settle()` is enough
   will write a flaky assertion over a state that is still moving;
5. the same input sequence replayed under a different scheduler and compared with
   `store_equiv(..., eq)` up to a `calculus.rename` bijection (Thm 80);
6. the same input sequence captured as a `trace.Trace` and replayed through `calculus.apply_step`
   as the oracle — Theorem 68's counterfactual is the composition of `calculus.state_map` over the
   other fibers' steps, compared `≃_K` against the calculus's L-Unload **and** against the live
   store after each recovery the runtime performed, Lemma 78 is `trace.transpose`, Lemma 79 is `trace.delete_episode`, and
   Theorem 80(1) is `trace.canonicalise`. **This asyncio-versus-calculus pass is an extrapolation,
   not an instance of the theorems**, and the test module says so in its docstring: the theorems
   quantify over rule sequences, and the shell's trace is one such sequence only insofar as the
   conformance test establishes it;
7. a step budget from `trace.bound` (`(K+3)(V(n)+1)` per fiber), so non-termination fails rather
   than hangs — except in `test_assumption_is_load_bearing`, which asserts the budget *is* exceeded.

Scheduling-order assertions are forbidden: the rules are nondeterministic (lines 1913–1917) and
only the quiescent result is order-independent.

---

## 5. Work breakdown

19 units in 7 waves. **U1 creates every file** — `pyproject.toml` with all 20 gate rows, the full
exclude list and the two-entry `no-hidden-global-mutation` allow list, `__init__.py` with the full
re-export set, every module as a signature-only stub whose bodies `raise NotImplementedError`, and
**all 20 test files, `tests/conftest.py`, `tests/cordis_catalogue.py`, `README.md` and
`CLAUDE.md`** — so
that from wave 2 onward the gate runs, `import cordis` works, mypy type-checks the whole package,
and each later unit replaces bodies only in the files it owns. After U1, ownership of each file
transfers to the unit listed for it; **no two later units touch one file.**

**The wave invariant, stated correctly.** It is *not* "no wave contains an edge between two of its
own units": `modules = ["composition"]` is a real §3.1 edge from U6 to U5, both in wave 2. The
invariant that actually holds, and the one that makes the waves parallel, is: **no wave contains an
edge to another unit's *bodies*, because U1 has already written every shared declaration.** A
wave-2 unit can import and annotate against a sibling's types the moment U1 lands; what it may have
to wait for is only a sibling's *behaviour* in its own test run, which each unit's `depends` column
marks as a soft dependency. **Every module named in a unit's §3.1 import row is covered by that
unit's `depends`, directly or through a unit already listed there** — that is the property to check
when a row changes, and the three places an earlier draft broke it (`testing` imports `coeffects`
with U3 missing from U12; `calculus` imports `effects` with U2 missing from U9) are fixed below.

### 5.0 What "done" means for a unit in this phase

**No unit's acceptance is "`scripts/check libs/cordis` green", and the design does not ask for it.**
Per the root `CLAUDE.md`, `scripts/check` on one member still runs every gate over everything ("the
gates always see everything") and `scripts/arch-check` runs the root gate plus each library's. With
`libs/cordis` replaced wholesale (R-F), the call sites outside cordis that import
`cordis.composition`, `cordis.loader` and `cordis.testing` stop resolving, so strict mypy over
`[tool.mypy] files` fails and the root gate's `cordis-public-api`, `under-exposed-access` and
`plugin-layering` rules all report findings — **before any ported line is wrong**. The owner's own
scope statement ("the workspace is expected not to import cleanly meanwhile") and a workspace-wide
green are incompatible, so every unit below is accepted against what is attainable:

```
uv run pytest libs/cordis -q
MYPYPATH=libs/cordis/src uv run mypy --explicit-package-bases libs/cordis/src libs/cordis/tests
cd libs/cordis && PYTHONPATH=../.. uv run pypeeker index src tests && PYTHONPATH=../.. uv run pypeeker check --strict
uv run ruff format --check libs/cordis && uv run ruff check libs/cordis
```

(The first, second and fourth run from the repository root; `../..` in the third is that root,
reached from `libs/cordis`, and every one of the four is copy-pasteable as printed.)

Two of those four are not the obvious spelling, and both were checked against this repository
rather than assumed:

- **`pypeeker check` has no `--config` flag.** Its options are `--baseline`, `--update-baseline`,
  `--strict`, `--fix`, `--fix-until-clean`, `--fix-max-iterations`, `--plan` and `--no-refresh`; it
  reads the *nearest* `pyproject.toml`, which is why `scripts/arch-check` runs it with `cwd=gate`
  and why the command above `cd`s first. **The `index` call is not optional either.** Per the root
  `CLAUDE.md`, `check` "doesn't build the index, and against a missing index it passes silently" —
  it refreshes the entries the index already has but never adds one — so a bare `check` on a fresh
  checkout, or after any unit adds a module, greens a gate it never ran. `pypeeker index src tests`
  is what makes the command mean something; it is cheap and idempotent, so every unit runs it.
  **And both calls need the repository root on `PYTHONPATH`**: the gate's `plugins` entry is
  `pypeeker_rules.apps`, which lives at the repository root, so a bare `cd libs/cordis && uv run
  pypeeker check` dies with `CheckConfigError: could not import check plugin
  'pypeeker_rules.apps': No module named 'pypeeker_rules'`. `scripts/arch-check` sets it itself,
  so only a unit running the command by hand meets this.
- **`mypy` needs `--explicit-package-bases`.** `tests/conftest.py` imports the catalogue as
  `from libs.cordis.tests import cordis_catalogue` (§4: a bare `import cordis_catalogue` raises
  `ModuleNotFoundError` under this repository's `--import-mode=importlib` with no `pythonpath`), and
  without the flag mypy dies with "Source file found twice under different module names:
  'cordis_catalogue' and 'libs.cordis.tests.cordis_catalogue'". Both failures were reproduced here.
  **The flag alone is not enough, and `MYPYPATH=libs/cordis/src` is the other half** (corrected at
  wave 1 after U1 and its review both hit it, and reproduced a third time at integration): with the
  repository root as the only package base, every source file resolves *twice* — as `cordis.errors`
  through the installed editable package and as `libs.cordis.src.cordis.errors` from the path — and
  mypy stops with "Source file found twice under different module names: 'libs.cordis.src.cordis.
  errors' and 'cordis.errors'" **before checking anything**, so the bare command greens nothing and
  fails nothing. With `MYPYPATH` naming the member's `src`, the package base for the sources is that
  directory and the files resolve once: 43 files, clean. (Over `libs/cordis/src` alone the flag can
  be dropped entirely — 21 files — but then `tests/` is unchecked, which is not the acceptance.)

A third thing no unit's acceptance can be read without, found at wave 1 and true until wave 7:

- **`over-exposed-module-symbol` is red until the consuming unit lands, and that is not a finding
  against the unit that meets it.** The rule counts references across the whole indexed corpus, and
  under `[tool.pypeeker.visibility] mode = "library"` the only thing that exempts a name is a
  re-export from the package `__init__` (pypeeker's *barrel exemption*, `dsl/visibility.py`: a
  module-level `__all__` does **not** protect a name). So a module whose public functions no other
  module and no test calls yet reports one finding per name — at wave 1, **88** of them across the
  nine stub modules whose consumers and suites are unwritten (`calculus` 19, `decisions` 18,
  `composition` 13, `trace` 12, `coeffects` 10, `hmr` 5, `modules` 5, `loader` 3, `testing` 3),
  while `errors`, `keys`, `model` (written in full) and `effects`, `engine` (re-exported from
  `cordis`) report none. The mechanism is visible in the data rather than inferred:
  `composition.Entry` is unflagged because `modules.py` annotates against it, while
  `composition.reconcile_entry` is flagged because nothing references it yet. **Each name clears
  when the unit that consumes it, or its own test module, lands**, so the count falls to zero over
  waves 2–7 by construction. (Measured at the **wave-4 integration**: 88 → **20**, exactly the
  three modules whose units are still stubs — `trace` 12 (U14), `hmr` 5 (U18), `loader` 3 (U16) —
  with `calculus`, `decisions`, `composition`, `coeffects`, `modules` and `testing` all at zero.
  The last of those took one annotation rather than an allow-list entry: `Driven` is `drive`'s
  return type and no test named it, so `..._testing.py` now annotates one call
  `driven: Driven = await drive(...)`, which is the use a caller writing a fixture around `drive`
  would make anyway. §3.3 was **not** padded.) A unit is therefore accepted when `check --strict` reports nothing
  *but* such names, and reports them only in modules the unit does not own; every other rule,
  `import-boundaries` under `strict = true` included, must report nothing. Three routes to an early
  green were each considered and rejected: padding §3.3 (write it exactly as given — padding a gate
  to a green it has not earned is the same move as weakening a test), re-exporting the nine modules'
  internals from `cordis/__init__.py` (which would make `decisions.digest` and `calculus.apply_step`
  package-public API, contradicting §1's "everything else below is internal to cordis"), and
  `--baseline` (which would silently accept a real finding that coincided with one of these, and
  would have to be edited by units that do not own it).

The workspace-wide gate, the root-gate rules and `scripts/check` belong to the **migration phase**,
which is out of scope here. A unit that cannot be accepted by the four commands above is a unit
whose acceptance is written wrong.

Two more things U1 must ship for the waves below to be honest: the **20 gate rows** (a module with
no row fails `strict = true`, so a missing row fails every later unit), and `conftest.py`'s
`FakeHost`/`FakeFiber`/`FakeContext` — minimal implementations of `model`'s three Protocols. They
are what let `fiber.py` and `context.py` be tested in wave 4 without `registry.py`, which is the
whole point of the R-E split.

### Wave 1 — the signature skeleton

| id | title | owns | depends | brief | acceptance |
|---|---|---|---|---|---|
| **U1** | shared types, protocols, errors, gate | `pyproject.toml`, `src/cordis/__init__.py`, `src/cordis/py.typed`, `src/cordis/errors.py`, `src/cordis/keys.py`, `src/cordis/model.py`, signature-only stubs of the other 17 modules, `tests/cordis_catalogue.py` (empty, filled by U4), `tests/conftest.py`, `tests/test_cordis_keys.py`, **and skeletons of the remaining 19 test files** — `test_cordis_effects.py`, `test_cordis_engine.py`, `test_cordis_coeffects.py`, `test_cordis_authoring.py`, `test_cordis_inspection.py`, `test_cordis_independence.py`, `test_cordis_calculus.py`, `test_cordis_trace.py`, `test_cordis_decisions.py`, `test_cordis_fiber.py`, `test_cordis_context.py`, `test_cordis_lifecycle.py`, `test_cordis_ordering.py`, `test_cordis_invariants.py`, `test_cordis_composition.py`, `test_cordis_loader.py`, `test_cordis_modules.py`, `test_cordis_hmr.py`, `test_cordis_testing.py` — **plus `README.md` and `CLAUDE.md`** as stubs, since U19 rewrites them and cannot own a file nothing created | — | Write §1.1, §1.2 and **§1.2b** fully — `model.py` is a wave-1 deliverable in its entirety, bodies and all, because it has no bodies and because every later unit annotates against it. Drop `venusian`. Write §3.1's 20-row `allow` table, §3.2's exclude list and §3.3's allow list. Every other module gets its public names with full annotations and `raise NotImplementedError` bodies. **Every public *type alias* and every public frozen-dataclass *declaration* is written in full** — `Inverse`, `Composite`, `Chain`, `Accumulator`, `Effect`, `Callback`, `Shape`, `Guard`, `Spawn`, `Dispose`, `KeyEq`, `Operation`, `Coeffect`, `Store`, `Realms`, `Intercepts`, `Impl`, `View`, `Target`, `FiberState`, `Candidate`, `NotifyTest`, `Instantiation`, `FiberLike`, `ContextLike`, `HostLike`, `Component`, `Update`, `ConfigCell`, `Origin`, `Reliance`, `Quiescence`, `Claim`, `Frame`, `Entry`, `Tree`, `Change`, `Classification`, `IsolationPatch`, `RealmMove`, `NoProvider`, **`ReloadPlan`**, **`Backup`**, **`HmrConfig`**, **`IncludeConfig`**, `State`, `Row`, `Step`, `Rule`, `NINE`, `Trace`, `Episode`, `Cell`, `CellKind`, `Violation` — because that is what makes waves 2–4 genuinely parallel: a later unit's module can annotate against another's types without waiting for its bodies. The four bolded ones are the ones an earlier draft left appearing only inside signatures, so U6 could not write `plan_module_reload`'s return type and U18 could not write `invalidate_caches`'s argument without asking what the fields were; their fields are in §1.12, §1.13 and §1.14. `conftest.py` gets the `Ledger`, the toy key set, a **complete** `FakeResolver` (`load`/`imports` over two dicts — finished here, not stubbed, because `conftest.py` is U1's alone and U16 and U18 both need a working one and may not touch the file), **`FakeHost`/`FakeFiber`/`FakeContext`** — likewise complete — and the three catalogue fixtures, which import the catalogue **inside the fixture body** and **as `from libs.cordis.tests import cordis_catalogue`**, never at module scope and never bare (a `conftest.py` that raises at import fails collection for the entire suite; a bare `import cordis_catalogue` raises `ModuleNotFoundError` under this repository's `--import-mode=importlib`). `cordis_catalogue.py` itself is created empty here and filled by U4. | the four §5.0 commands green **as §5.0 reads them** — `pypeeker check --strict` reporting nothing but `over-exposed-module-symbol` on names whose consumers are still stubs (88 at this wave), every other rule silent — with every test but `test_cordis_keys.py` collected-and-skipped (which is what the 19 test-file skeletons are for); `import cordis` succeeds; `Realm()` identity equality; `Key` equality by `name` alone with `metadata`/`view`/`eq`/`commutative` excluded from compare; `NoTarget is NoTarget` and `NoTarget` distinct from `frozendict()`; `FiberState` has exactly four members |

### Wave 2 — the pure bottoms (five-way parallel; every unit depends on U1 alone)

The import rows between these modules are **type-level only** and U1 has already written those
types, so no unit here waits on another's bodies. Where a unit's *tests* want a merged
predecessor's real behaviour rather than its stub, that is noted as a soft dependency — it changes
when the unit's suite is run, not when its source can be written.

| id | title | owns | depends | brief | acceptance |
|---|---|---|---|---|---|
| **U2** | the effect algebra | `src/cordis/effects.py`, `tests/test_cordis_effects.py` | U1 | §1.3. `read_callback`'s **four-way** dispatch (`aiterator`/`iterator`/`coroutine`/`value` — four, as `Shape` and §2.1 both say); `advance` as the one-step helper over both iterator shapes; `Chain` as a **tuple**; `fold` as a **pure, synchronous** prepend (**LIFO per R-A**) — the await lives in `lifo`, never here; `lifo` as an **iterative loop**, sequential, never `gather`, continuing past a raise, grouping with `BaseExceptionGroup` and **re-raising a `CancelledError` instead of collecting it**; `composite`; the `Accumulator` cell **with its `epoch`**, bumped by `reset` and checked on a push that carries one; `compose_effects` as Definition 9 (`g` first, inverse `s ∘ t` with `s` applied after `t`). | the Thm 4/7/10/11/13/14/15/16 rows of §4.1, plus `test_read_callback_is_four_way`, `test_deep_accumulator_unwinds` (2000 inverses), `test_cancelled_inverse_propagates_after_the_rest` and `test_compensation_carries_no_independence` |
| **U3** | the coeffect algebra | `src/cordis/coeffects.py`, `tests/test_cordis_coeffects.py` | U1 | §1.4. `realm_of` as a **pure read** of `realms.get(key) or key.own_realm` — the diagonal is `Key`'s own field, created at construction, never memoised into a frozen dataclass (**and read §1.2's `Key` row first: that field makes the diagonal per-object, not per-name, and `R ⊇ K`'s `realms.get(key) or key` is the alternative U3 owns**); `read` returning the store's own `Impl`; `plan_set` checking Definition 20's precondition **and** Definition 48's `dom(σ_n) ⊆ p_n` and returning the resolved realm or the refusing error, never mutating; `plan_unset` against the captured realm; `derive_metadata`'s right-biased merge; `effective_metadata`; `satisfies`; `classify` (Definition 22); `apply_operation` as eq. 31's lift. Names no inverse and builds none. | the Def 19–27, Def 22, Def 29/eq.-31 and `test_set_within_provision`-decision rows |
| **U4** | components, authoring, the toy catalogue | `src/cordis/component.py`, `src/cordis/authoring.py`, `tests/cordis_catalogue.py`, `tests/test_cordis_authoring.py` | U1 | §1.5, §1.6, plus **`tests/cordis_catalogue.py`** — every toy component the `CONFLUENT`/`PARTIAL`/`FAILING` partitions are drawn from (§4), owned here because this is the unit that makes `@component` real; U13, U15 and U19 consume it through `conftest`'s fixtures and own none of it. `Component` with `inject` as `frozendict[Key, metadata\|None]`; `bind_config` folding config in at `use` time; `@component`; `Deps` collecting `cls.keys` in `__init_subclass__`; `Dependency.__get__` reading **the `ContextLike` its `Deps` was constructed with** and delegating to `ctx[key]` — no frame inspection, one fixed chain; and **`Update`/`ConfigCell`/`bind_cell`**, §1.5's `config`-delivery pair, with `@component(update=...)` declaring the hook (U16 is what writes the cell). | a decorated async generator yields a `Component` with the declared `inject`/`provide`; a component declaring `update` round-trips a payload through its cell without a reload, and one declaring none is bound with `bind_config`; `Dependency.__get__` raises `UndeclaredAccess` through `conftest`'s `FakeContext`; a `Deps` built on one context never resolves against another; mypy infers `V` through `Dependency[V]` |
| **U5** | entries and reconciliation | `src/cordis/composition.py`, `tests/test_cordis_composition.py` | U1 | §1.11. `reconcile_entry`'s five-way dispatch in the paper's order with `rebuild` short-circuiting; `reconcile_children`'s keyed diff; **`resolve_names`**, total over the entry's named keys and raising `UnknownKey`; `realms_for`'s two scoping rules over the resolved keys; `plan_isolation`/`plan_splice`, with **`provider_tag` set to `NoProvider` when the old realm slot is unbound** and `plan_splice`/`affected` then reading the provider as not satisfying `own`; `affected` returning a `model.NotifyTest`; `parse_tree`/`format_tree`, **and `tree_from_data`, the one reader both of those routes end at** (public so `loader.include`'s injected parser reaches it without a `json.dumps` round trip — §1.11). `group`/`include` are **not** here — they call `ctx.use` and live in `loader.py` (U16). | the Def 81, §5.2.1, Alg 7-plan and `test_impl_carries_its_provider` rows, plus: a typo in an entry's `isolate` raises `UnknownKey` naming the entry rather than reassigning nothing |
| **U6** | module classification | `src/cordis/modules.py`, `tests/test_cordis_modules.py` | U1 *(soft: U5's real `Entry` for its suite — U1's `Entry` declaration is sufficient to write against)* | §1.12. `classify_modules` reproducing Algorithm 8 **as written**, including Line 19's missing `progress ← true`, iterating a per-pass snapshot of `pending`; `dependencies`; `detect_stale` **iterated to a fixpoint** (OD-10), returning `(invalidation_set, stale)`; `plan_module_reload` expanding dotted prefixes and naming the parent attributes. | the Alg 8/9 rows, `test_detect_is_order_independent` **and** `test_detect_cascades_to_a_fixpoint` (two entries sharing an unchanged helper come out both stale) |

### Wave 3 — the per-step decisions and Algorithm 1

| id | title | owns | depends | brief | acceptance |
|---|---|---|---|---|---|
| **U7** | the decisions | `src/cordis/decisions.py`, `tests/test_cordis_decisions.py` | U1, U2, U3 | §1.7. `digest` as the **uid** projection of the `Impl` map; `target_view` (⊥ on retired or any key without an **ACTIVE** provider, **and no `failed` parameter** — R-H); `resolve` **synchronous**, returning the store's own `Impl`s; `quiet` with the outcome-keyed clause; `relied` over committed views **and** `relied_coarse` taking the fiber's `provide` and realms over a `Reliance` that carries `inject`; `provided` as the dynamic `dom(σ_n)`; `plan_insert` over the whole registry at `(k, r)` pairs; `candidates` with a **required** `NotifyTest` and the one-refresh-per-fiber semantics, plus **`realm_test(origin)`**, Algorithm 3 Line 5 as its own named pure function; `decide_refresh` (**`failed` is `origin == "iteration"`, and collapses both the load and the unload branch to `"record"`**), `decide_reload_exit`, `decide_unload_exit` (**taking `origin`; two branches, no `"failed"`**). `resolve_access` returning an `Impl`. | the Def 53/54, R-D, R-H, R-G-`decide_refresh`, O-Insert-premise, `provided`, `relied_coarse`, Alg 3 L5, Alg 5-branch, `test_recovery_failure_does_not_withhold_re_entry` and Alg 6 rows |
| **U8** | the engine | `src/cordis/engine.py`, `tests/test_cordis_engine.py` | U1, U2 | §1.9, §2.1. `Guard`, `Spawn` as a **generic callable `Protocol`** (`arm` spawns `execute`, whose result is not `None`), `Dispose`; `execute` **writing into a caller-supplied `Accumulator` sink and returning only the raise** — one guarded loop over **all four** `Shape`s, so a coroutine- or value-shaped callback is Definition 19's degenerate one-step iterator and still consults the guard first; fold-before-termination; a raise returned with the sink already complete; `CancelledError` **re-raised, never returned**. `arm` taking `spawn` and an `on_raise` hook as parameters (it must never call `create_task`, `ensure_future` or `TaskGroup` itself), `armed` flipped before the await, the await **shielded**, **at-most-once as a shared completion task every caller awaits** (not a flag, so a second caller returns only once the inverses have run and a cancelled first caller strands nothing), **reentrancy detected by `asyncio.current_task() is task` before any flag and with no `running` flag at all**, reporting a callback's raise through `on_raise` **when it happens** rather than at disposal, synchronous spawn and synchronous return. | every Alg 1 row plus §2.9, OD-6, `test_coroutine_callback_consults_the_guard`, `test_dispose_completion_is_shared`, `test_nested_effect_composes_lifo` and `test_reentrant_dispose_raises` |

### Wave 4 — the calculus, the two independent shell halves, the test seam

The three shell files have no edge between them (§3), so `fiber.py` and `context.py` land together
here and are tested against `conftest.py`'s `FakeHost`. That is what the R-E protocol split buys:
the unit every reviewer named as the serial bottleneck becomes three units, and two of them run in
parallel one wave before the third.

| id | title | owns | depends | brief | acceptance |
|---|---|---|---|---|---|
| **U9** | the reference calculus | `src/cordis/calculus.py`, `tests/test_cordis_calculus.py` | U1, **U2**, U3, U4, U7 *(U2 because `calculus`'s §3.1 row names `effects`)* | §1.8. Immutable `State`/`Row` (with `outcome`)/`Step` (with `error`); `Rule` with the **tenth** member `L-Divert-Fail` held outside `NINE`; `applicable`/`apply_step` factored as `edit ∘ state_map`; `enabled`; `sigma` vs `sigma_at`; `well_formed`; `precedence`/`acyclic`; `support`; `vestigial`; `rename`; `store_equiv`/`store_equiv_at`/`state_equiv`/`projection_equiv`, **each taking an `EqLookup`**. Reuses U7's `target_view`/`relied`/`quiet`/`provided`/`plan_insert`; restates none — which is what makes the oracle and the shell agree on every premise by construction. | the Def 48–57, Def 58, Def 63/Thm 64, Def 72, Def 74/Lemma 75 and nine-rule rows, plus `test_failed_fiber_is_removable` (O-Remove accepts a row carrying an outcome) and `test_equivalences_are_strictly_nested` |
| **U10** | the fiber | `src/cordis/fiber.py`, `tests/test_cordis_fiber.py` | U1, U2, U7, U8 | §1.10b. Definition 49's fresh tuple `⟨d, p, e, π, ∅, ⊥, 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾⟩`; one `Accumulator` cell per fiber, which is the slot `ctx.effect` writes and `unload` applies; the `failed` property; the monotone `retire`, which sets `retired` and calls **`host.refresh`** (not `divert` — with `τ` set, `target_view` yields ⊥ anyway, and `refresh` keeps one path; `divert` is for the §2.4 *closure*, which passes ⊥ explicitly because it must **not** recompute); `__await__` looping until settled and awaiting **`asyncio.shield(inertia)`** each turn. Reaches its runtime only through `HostLike`. **Keep `Fiber` a plain class with an `__init__`, not a dataclass** (measured at wave 1 on `conftest.FakeFiber`, which had to be reshaped for it): a dataclass *field* typed `Callable` reads to mypy as a method, so `apply: Callback` fails `FiberLike`'s structural match with "expected settable variable, got read-only attribute" and the whole protocol then fails. A plain default and a `default_factory` both fail; assigning in `__init__`, with or without class-level annotations, passes. | the Def 49 fresh-fiber, O-Retire monotonicity, `test_await_follows_the_chain` and `test_cancelled_waiter_does_not_kill_the_transition` rows |
| **U11** | the context | `src/cordis/context.py`, `tests/test_cordis_context.py` | U1, U2, U3, U4, U7, U8 | §1.10a, §2.2, §2.4, §2.6. `Context` with **one mutator and no other**: `effect` delegating to `engine.arm` over **the fiber's** accumulator and passing the fiber's failure route as `on_raise`; `get`; `set` with the **eager synchronous precondition check** and the re-checking callback; `isolate`/`intercept` as silent derivations, with `_realms`/`_intercepts`/`_tags` as **per-`Context` overlays resolved through `_parent_ctx`**, never copied tables (§1.4, and eq. 64 depends on it); **`rewrite`**, the one mutator Algorithm 7 Lines 6/8 and §5.2.1's `metadata` go through, public because `registry.py` calls it and reached only from there; `use` with the PEP 696 `use[C = None](component, config: C \| None = None)` signature, checking O-Insert eagerly, delegating construction to `host.instantiate` and **inserting inside the callback**, whose inverse writes `fiber.retired = True` and **then** calls `host.divert(fiber, NoTarget)` (Definition 52: the inverse *is* the O-Retire); `__getitem__` materializing the frame chain; `tag`; `derive_for`. Holds no accumulator and constructs no `Fiber`. | the Def 23/25/27-shell, Alg 2/4/6-shell, the three-way sharing rule, `test_precondition_raises_to_the_caller`, `test_set_within_provision`, `test_read_goes_through_the_impl`, `test_stale_episode_cannot_install` and §4.4-Isolation rows |
| **U12** | the test seam | `src/cordis/testing.py`, `tests/test_cordis_testing.py` | U1, U2, **U3**, U4, U8 *(U3 because `testing`'s §3.1 row names `coeffects`)* | §1.16. `drive` over **its own private stub `FiberLike`/`ContextLike` pair** — not `conftest`'s fakes, as this row said until the wave-4 integration: `src/cordis/testing.py` is a source module, so importing `libs.cordis.tests.conftest` would make the shipped package depend on its own test suite (and violate the root gate's `plugin-layering`), and independently `FakeContext` carries neither `set` nor `use`, which every provider in `cordis_catalogue.py` calls. With the PEP 696 signature `drive[C = None](component, config: C \| None = None, ...)` — `config: C = None` on a bare type parameter is a strict-mypy error; `Driven.revert` applying LIFO; `step_through`. | `drive` collects a component's inverses without a `Runtime`; `revert` restores the ledger; `step_through` stops at each `Maybe(ℑ)` boundary |

### Wave 5 — the runtime, the trace layer, independence

| id | title | owns | depends | brief | acceptance |
|---|---|---|---|---|---|
| **U13** | the runtime | `src/cordis/registry.py`, `tests/test_cordis_lifecycle.py`, `tests/test_cordis_ordering.py` | U1, U2, U3, U7, U8, U10, U11 | §1.10c, §2.3, §2.5, §2.5a. `Runtime` implementing `HostLike`: the instance-field uid allocator, the one store (**every mutation an await-free read-modify-write, no store value held across an await** — §1.2b), `instantiate`, **`remove` as O-Remove** (four premises enforced, row dropped — which is Table 2's "uid cleared", §11), `notify` building Algorithm 3 Line 5's test as `decisions.realm_test` over the *notifying* context's realms when the caller passes none, `refresh` → `divert` → `reload(fiber, target)`/`unload` with **every §2.5 ordering constraint and every row of §2.5a's refinement map** — the decided target passed in rather than re-read, the `resolve is None` exit that takes no L-Begin, the `return_exceptions=True` drain, and the **await-free `finally`** on both transitions so no escaping exception can leave `inertia` set; `spawn`/`spawn_transition` with the owned task set and **no `TaskGroup` anywhere**, `spawn_transition` the only counted one so `settle()` agrees with `quiet` by construction; `settle`/`idle`/`shutdown` by exact counting. **§2.5a is this unit's review contract** — a reviewer checks the map line by line against the code before the tests are read. | the Alg 3/5-shell, Thm 70/71, §4.4 Failure, §6.5-cycle, `test_retire_does_not_double_unload`, `test_retired_child_does_not_reactivate`, `test_remove_premises`, `test_unresolved_reload_takes_no_l_begin`, `test_unload_survives_a_failing_drain`, `test_settle_counts_transitions_only`, `test_cancellation_is_not_an_outcome`, `test_armed_effect_raise_fails_the_fiber`, `test_sibling_survives_a_failure` and `test_settle_is_exact` rows |
| **U14** | the trace layer | `src/cordis/trace.py`, `tests/test_cordis_trace.py` | U1, U9 | §1.8b. `Trace`/`states`/`episodes`/`replay(skip=, window=)`/`transpose`/`delete_episode`/`canonicalise`/`bound`/`writes`/`table1`/`Violation`. `table1` is **Table 1 transcribed as data**, one row per rule over `NINE`. | the Lemma 59-via-`table1`, `test_failure_is_a_skippable_step` rows, and: `replay(skip={n})` on a hand-built trace reproduces Theorem 68's right-hand side; `delete_episode` refuses an open episode |
| **U15** | independence | `tests/test_cordis_independence.py` | U2, U3, U9 | §3.3–3.4 as property tests over toy `𝒜_k` built from U1's `Operation`/`Coeffect`: `reach`/`𝔐(i)` generators, the four pairwise commutations, **Theorem 43 over every permutation for small n**, a fresh-id table (commutative) against an ordered chain (not), Theorem 47's disjointness. No production module is owned. | every Lemma 32–41, Def 42/44/46, Thm 43/45/47 row, plus `test_commutativity_witness_discriminates` |

### Wave 6 — the loader and the views

| id | title | owns | depends | brief | acceptance |
|---|---|---|---|---|---|
| **U16** | the loader | `src/cordis/loader.py`, `tests/test_cordis_loader.py` | U1, U5, U7, U11, U13 | §1.13, plus §2.7 for Algorithm 7. `Resolver` Protocol; `Loader.keys` as the name→`Key` index `resolve_names` consumes; `group` and `include` as ordinary components, `include` parsing **JSON by default with an injectable parser**; `Loader.apply` driving `reconcile_entry`/`reconcile_children` and loading concurrently; **one named member per `Change`** — `revise`, `patch_isolation`, `apply_metadata` (one `ctx.rewrite(intercepts=…)`, no transition, no notify), `apply_config` (the per-entry `ConfigCell` the loader owns and `Instantiation.apply_for` closes over, the component's `update` hook, and a fall back to `revise` on a material change or an absent hook), `disable` (an O-Retire and an await) and `enable` (a `revise`, never an un-retire); **the realm table with a per-name reference count**, releasing a shared `Realm` when the last entry naming it goes (lines 3430–3431) and asserting its store slot is empty; `patch_isolation` with the compute-before-swap / splice-and-notify-after ordering, the two in-place writes through `Runtime.rewrite_context`, OD-12's full unload-then-reload, and one batched `notify` taking U5's `affected` directly; `revise` as §4.4's retire→deactivate→**`runtime.remove`, children before parent**→reinsert composite with a fresh `Fiber`; `read_tree`; `boot`. | the Alg 7-shell, §4.4 Config and §5.2.1-shell rows, plus **`test_patch_isolation_equals_revision`**, `test_splice_against_a_transition_in_flight`, `test_delimiter_is_inherited_after_rewrite`, `test_revise_reinserts_at_the_same_keys`, `test_shared_realm_is_reclaimed`, `test_metadata_is_in_place`, `test_config_update_endpoint_equals_revision` and `test_disable_then_enable` — without the first, the shorter route is unjustified (§2.7) |
| **U17** | inspection | `src/cordis/inspection.py`, `tests/test_cordis_inspection.py` | U1, U7, U9, U13 | §1.15. `fibers`/`bindings`/`quiet`/`explain`, with `FiberInfo.label` as the one place `FAILED` exists. | `explain()` renders a quiescent, a stuck and a failed composition distinguishably, and shows what a failed fiber would be running against; `quiet()` agrees with `calculus.quiet` on the same state |

### Wave 7 — HMR and the whole-system suite

| id | title | owns | depends | brief | acceptance |
|---|---|---|---|---|---|
| **U18** | HMR | `src/cordis/hmr.py`, `tests/test_cordis_hmr.py` | U6, U13, U16 | §1.14, §2.8. `reload_modules` as Algorithm 10 with the full-retire-awaited swap, **`Runtime.remove` children-before-parent before each reinsertion** (without it Lemma 62(2) makes the swap raise `ProvisionConflict`), and the all-or-nothing rollback over the whole batch; `invalidate_caches`/`restore_caches` covering `sys.modules`, dotted-prefix submodules, parent-package attributes and `linecache`, **named in `pyproject.toml`'s two-entry `no-hidden-global-mutation` allow list** (§3.2: a subscript store through an imported module arrives at that rule, not only at `no-impure-functions`); `hmr` as an ordinary component. | the Alg 10, §5.2.2 and cache-invalidation rows; a module whose `find_spec(...).origin is None` never enters `accepted` |
| **U19** | the invariants suite, docs | `tests/test_cordis_invariants.py`, `README.md`, `CLAUDE.md` (all three created as stubs by U1) | U9, U13, U14, U16, U12 | §4.2's seven-step harness over the **partitioned** catalogue, with every `check()` preceded by `await runtime.idle()` as well as `settle()` (§1.10c: quiescence is the fiber-level transition, so `settle()` alone does not guarantee store stability); rewrite `README.md` as the design doc against the paper's own definitions — its "What is not here" section re-pointed and **extended with the three standing author obligations**: the unchecked inverse witness (lines 3055–3061), the unchecked commutativity witness (Definition 46), and the unchecked *confinement* of coeffect operations (Definition 29, §1.4 `apply_operation`: the port ships the lift but no `Context` method invokes it, so an author who mutates a bound value directly silently unmeets the hypotheses of Theorems 43/47/68). Rewrite `CLAUDE.md` as the code layout and the gate, carrying **§2.5a's refinement map** and the `TaskGroup` prohibition with its reason. | every Lemma 59–62, Thm 64/68/70/71/73/80, Cor 69, Lemma 77/78/79 and conformance row, each against the fixture §4 assigns it; the four **§5.0** commands green |

Parallelism: wave 2 is five-way, wave 3 two-way, wave 4 four-way, wave 5 three-way, wave 6 two-way,
wave 7 two-way. **No wave contains an edge to another unit's bodies** — the invariant as stated in
the preamble, U1 having written every shared declaration — and no file is owned by two units: the
one file two units would otherwise have needed, `tests/conftest.py`, stays U1's alone because U1
ships `FakeResolver` and the three fakes **complete** rather than stubbed. Every new member added by
this revision lands in exactly one unit: `Runtime.remove`, `spawn_transition` and the two terminal
handlers in U13; the realm refcount, `apply_metadata`/`apply_config`/`disable`/`enable` and the
`ConfigCell` writes in U16; `Context.rewrite` and the overlay resolution in U11, with `Runtime.rewrite_context` in U13; the `Accumulator`
epoch, `advance` and the four-way `Shape` in U2; the `execute` sink, the shared completion task and
the identity-based reentrancy check in U8; `Update`/`ConfigCell`/`bind_cell` in U4; `Origin`,
`realm_test` and the widened `relied_coarse`/`Reliance` in U7; `ReloadPlan` in U6 (declared by U1);
`Backup`/`HmrConfig` in U18 (declared by U1). None of them adds a §3.1 import row — the `update`
hook is declared in `component`, which `loader` already imports. There is no longer a fat-module
bottleneck: the longest single unit is U13, one file realizing Algorithms 3 and 5, and §2.5a is its
reviewable contract.

---

## 6. Open decisions for the owner

| id | decision | options | recommendation |
|---|---|---|---|
| **OD-1** | How declared-dependency access is spelled | (a) `ctx[key]` only; (b) attribute access on the context only; (c) both: `ctx[key]` on the context **and** per-key descriptors on a component-local `Deps` class | **(c).** §5.1.4 (line 3311) wants the access to read "as if it were native structure of the context", and the TS realization is a `Proxy` `get` trap. Python has no equivalent: `__getattr__` fires only on *misses*, so a coeffect named `get`, `set`, `use`, `effect`, `isolate`, `intercept`, `registry` or `fiber` would silently resolve to the method instead — a live collision the TS `Proxy` avoids because it can tell a symbol key from a string one (line 2985–2987). So the context's own canonical surface is `ctx[key]` via `__getitem__`, which is also the paper's own bracket notation. §6.4 then **names Python's descriptor protocol `__get__` explicitly** (line 3819–3820) as the transparent-interposition primitive, and only descriptors give per-key static types (a `__getattr__` catch-all is what §6.4 calls the inferior "runtime reflection" fallback), so the typed authoring surface is a `Deps` subclass with one `Dependency[V]` per declared key. Both run the same Algorithm 6 walk. |
| **OD-2** | Ship `cordis.calculus` as production code, or keep the nine rules a test fixture | (a) ship it; (b) `tests/` only | **(a).** Theorems 68, 78 and 79 are stated over step traces and need a *replayable* model to test at all; Theorem 80 needs an independent oracle. Shipping it also makes the port's claim checkable: `inspection` reads the same predicates the rules do. Cost: one more internal module and ~400 lines. If the owner would rather not ship it, it moves to `tests/cordis_calculus.py` — but then `under-exposed-access` and the conformance test both get harder and `inspection` must restate `quiet`. |
| **OD-3** | `fiber.target`: the uid map itself, or a hash of it | (a) `frozendict[Key, Uid]`, compared by `==`; (b) `hash(...)`, compared by `==` | **(a).** Line **1830** says "the implementation holds the map in `fiber.committed` and a hash of it in `fiber.target`" — the §4.1 passage on the target comparison, not §6.5, which is where line 3830 falls. A hash admits collisions, and the whole point of the comparison (line 3273) is that "a provider that is replaced cannot be mistaken for the one it replaced". `frozendict` equality is the same single comparison with no collision risk. Documented as a deliberate deviation from line 1830's wording, not from its intent. |
| **OD-4** | `set`'s inverse: the realm captured at install, or re-resolved at disposal | (a) captured (Algorithm 2's closed-over `realm`); (b) re-resolved (Definition 25's `λ(ρ',σ'). (ρ', σ' ∖ ρ'(k))` read naively) | **(a).** Table 2 identifies Algorithm 2 as what Cordis implements, and removing what you installed is what Theorem 16's locality asks of an inverse. The two differ if `isolate` is called on the same lineage between the `set` and its disposal — where (a) is right, and a regression test pins it because a reader implementing straight from Definition 25 could plausibly choose (b) — **and also if Algorithm 7 Lines 13-14 move the install**, where neither spelling is right and `coeffects.installed_at` refines (a) to follow the move (§11). |
| **OD-5** | How interception reaches a value | (a) **literal Algorithm 2**: `@@store` holds plain values; a `Key` may declare a `Monoid` and a `view(value, metadata)`, applied at access time with `d(k) ⊕_k ι(k)`; (b) **uniform provider function**: every binding is `ψ : ℳ_k → 𝒱_k`, the plain case being `ℳ_k = None`, `ψ = const(v)` | **(a).** The paper never writes the combined `get` that consults `@@intercept` — Algorithm 2 Line 3 returns the stored value directly and takes no metadata argument, while Definition 27 types the store as provider-function-valued. Table 2 says Algorithm 2 is the implementation, and the TS reference resolves interception in the *service* (`Service[symbols.resolveIntercept]`), not in the store. (a) is Algorithm 2 verbatim when interception is unused and Definition 27 when it is, at the cost of one optional field on `Key`. (b) is more uniform but rewrites every `set` and every `get`. **This is a design decision, not a transcription** — the paper is genuinely silent and the owner should rule. |
| **OD-6** | `asyncio.CancelledError` during a transition | (a) the partial accumulator is **already** on `fiber.dispose` (`execute` writes into it as each inverse is produced, §2.1), so cancellation re-raises with everything recoverable and `reload`'s `finally` routes the fiber into UNLOADING; (b) treat it as a Ξ error and record it as the fiber's outcome; (c) swallow it | **(a).** §4.4's Failure extension is about a *location refusing* (a port bound, a file absent) — Ξ is the component's own errors, and a cancellation is the host's. Definition 49's lifecycle has no counterpart for it. (a) keeps the one guarantee that matters — nothing installed is unrecoverable — and leaves cancellation a host concern, not a component outcome. (c) is wrong: swallowing a cancellation breaks every caller, and it is also what returning the error as a value would amount to, which is why `execute` re-raises a `CancelledError` and returns only an ordinary raise. The host's cancellation is the one the task was asked for (`Task.cancelling()`); a `CancelledError` a component raises on its own is its outcome (§11.19). §2.1, §2.5 and U8's brief all state it this one way; an earlier draft had `execute` catching `BaseException` and *returning* it, which `reload` would then have written into `fiber.outcome` — making a merely cancelled fiber permanently un-re-enterable under `decide_refresh(failed=True)`, exactly what (b) is rejected for. |
| **OD-7** | `ctx.effect` called on a fiber that is already UNLOADING or INACTIVE | (a) raise, naming the component; (b) register and immediately dispose; (c) register onto the dead accumulator | **(a), raise.** (c) is **defect (a) of the present package** — `Fiber.perform` reads `self.stack` live after an await, so an undo pushed after teardown lands on an already-exited or detached stack and is silently lost (`runtime.py:101-111` against `:541`). Algorithm 1 Line 4's guard-before-the-first-step already means a torn-down context's effect is "never applied" rather than "applied then reverted", so (a) is the honest realization of that, and it turns a silent leak into an error message. (b) is defensible for a racing background task but hides an author error. **The guard is per *episode*, not per state tag.** `fiber.ctx` is built once at instantiation and reused across episodes, so after an unload→reload chain the state is LOADING again, the accumulator has been reset, and a background task left over from the closed episode would be free to push an inverse onto the **new** episode's accumulator — the old episode then closed "having installed nothing" when it had not, and the new episode's withdrawal reverts something it never installed, breaking Corollary 69's per-episode exactness in both directions. So `Accumulator.reset()` bumps an `epoch`, and a push carrying a stale one is refused with `DeadContext` (§1.3). **That closes it for `reload`'s own iterations only**, which pass the epoch to `execute`. `arm` captures none, so what `ctx.effect` and `ctx.set` refuse is the state: a task left over from a closed episode that registers once the fiber is LOADING or ACTIVE again is accepted, and its inverse reverts with the new episode. Corollary 69's per-episode exactness is therefore the author's obligation here: cancel a task in the inverses of the episode that started it. **Open for the owner:** bind a per-episode `ContextVar` in `reload` around `execute` (a task copies it at creation) and refuse a registration from another episode of this fiber; recommended, since `engine` already carries `_STEP` the same way. **One registration the state test does not refuse:** that of an armed effect's step still in flight when the fiber began to leave, which is reverted with that effect (§11.21). |
| **OD-8** | Entry `isolate`: one scalar annotation or a per-key mapping | (a) per-key `frozendict[str, bool \| str]`; (b) one scalar applying to every declared key | **(a).** Definition 81 calls it "an isolation annotation" (singular), but the very next paragraph says "the `isolate` field selects between two scoping rules **per key**" (line 3427), and Algorithm 7 operates over a *set* `Δ` of individually-changed keys — which only makes sense per key. Flagged because the definition's own wording is ambiguous. |
| **OD-9** | Algorithm 8 Line 19's missing `progress ← true` | (a) reproduce as written; (b) count frontier growth as progress | **(a), with a note.** Read literally, a frontier node discovered by Line 19 in a pass where nothing else progressed is defaulted to `declined` by Line 21 without ever being tested. (b) is a strictly more thorough fixpoint and changes only how many passes undecided nodes take to settle, never the extremes of the output. Reproduce the paper, flag it in the module docstring, and let the owner choose (b) deliberately if they want it. **One amendment at wave 2:** the claim that (b) "changes only how many passes undecided nodes take to settle, never the extremes of the output" is true of (b) and *not* of Line 9's **iteration order**, which this row's wording invited a reader to treat as equally free. A frontier url tested before a sibling that would have decided it falls to Line 19, and Line 21 then declines what Line 19 added — so the order changes `declined`, and `declined` is Phase 2's traversal boundary. Over a Python `set` that order is seeded per process, so `classify_modules` fixes it to ascending name order (§1.12) to be a pure function of its arguments at all. Choosing (b) would make the order immaterial, which is a second reason to prefer it. |
| **OD-10** | Algorithm 9's in/out `accepted` | (a) **fixpoint**: run the whole pass over `entries`, fold every stale entry's tree into `accepted`, repeat until no new stale entry appears; (b) literal in/out mutation; (c) snapshot: decide every entry against Phase 1's `accepted` and never grow it | **(a).** (b) makes `stale_entries` depend on the iteration order over `entries` — two entries sharing an unchanged helper `S`, one of which also imports the stashed `A`, give different answers depending on which is processed first, and over a Python `set` that order is not even stable across runs. But **(c) under-detects, and the cascade is the point**: lines 3551–3552 say why the mutation is there — "that tree is then folded into `accepted`, so every stale module along it is invalidated in the next phase". In the two-entry example, Phase 3 evicts `S` from `sys.modules`, so an entry left un-stale under (c) keeps a reference to the evicted old object and the process ends with two live copies of `S` — exactly the half-reloaded state Algorithm 10's transaction exists to prevent. (a) is order-independent *and* preserves the cascade. **The justification is determinism, not Theorem 80.** Theorem 80 is stated over orchestration steps, lifecycle rules and quiescent registry states; Algorithms 8–10 compute over a module import graph that no rule, definition or theorem in §4 mentions, and §5.2.2 offers no soundness result for HMR at all. Citing Theorem 80 here would make an engineering judgment look derived from the paper. |
| **OD-11** | Where `hmr`, `group` and `include` live | (a) inside `src/cordis/`, internal, re-exported from `cordis`; (b) three separate workspace members; (c) not built this phase | **(a) for now, stated as a deviation rather than assumed.** The paper puts all three *outside* the core — `@cordisjs/group` and `@cordisjs/include` (lines 3384–3386) and `@cordisjs/hmr` ("an ordinary component with no privileged hook", line 3490) — which this repository would express as members under `plugin-layering`, so (b) is the paper-faithful packaging. The owner's scope is `libs/cordis` only and splitting a package is a workspace change, so (a) keeps it in scope and costs little: each imports only what the core already exposes publicly, so lifting them out later is a file move. **One thing (a) cannot carry is a dependency**: §5.2.1 says `include` loads "YAML or JSON", and cordis is standard-library-only, so `include` parses JSON with `json.loads` and takes any other parser by injection (§1.13). If a plugin must import `cordis.hmr` directly, that needs a `cordis-public-api` edit in the root `pyproject.toml` — outside this scope. |
| **OD-12** | Algorithm 7 Line 9's bare `reload(entry.fiber)` on an already-ACTIVE fiber | (a) read it as a full unload-then-reload of the **same** fiber; (b) call `reload` literally; (c) take §4.4's revision composite instead, with a **fresh** fiber | **(a) as the shipped fast path, (c) as the semantics, and the two held to one tested endpoint.** (b) is plainly wrong: everywhere else `reload` is entered only from `refresh` (out of INACTIVE) or chained from `unload` (Line 34), and on an ACTIVE fiber it would overwrite `committed` and re-run `apply` **without disposing the still-installed old effects**. (a) is also why Algorithm 7 drives a transition directly rather than through `notify`/`refresh`: `fiber.target` is keyed by provider uid, which a reassignment of the entry's *own* realms does not change, so Line 3's guard would return early and the transition would never happen. **But (a) is not the calculus's answer, and the design says so**: §4.4 Isolation (lines 2932–2935) rules that "a fiber whose realm turns at runtime is one whose interface has changed, a revision the Configuration paragraph carries", because `d_n` and `p_n` are written once with a fiber's entry (Lemma 59(5)) — so (c) is the semantics, and (a) rewrites `d_n`/`p_n` on a live fiber, which a per-step Lemma 59 check over that path is specified to fail. Lines 2960–2964 license the shortcut at its endpoint only. §2.7 therefore ships (a), names the Lemma 59 exemption explicitly, and makes `test_patch_isolation_equals_revision` the thing that justifies it. The same exemption covers Line 8's in-place `entry.ctx[@@isolate] ← ρ'` where Definition 25 derives. |
| **OD-13** | The name of the unit-test seam | (a) `drive`; (b) something else | **(a), on its own terms only.** The migration argument an earlier draft made here — that keeping the name makes the later migration a signature change rather than a rename across 16–17 plugin test files — is **struck**: it is the one place the design kept something for the old package's sake, against R-F's "no name, shim, translation or test from the present package survives", and R-F already budgets for rewriting those call sites. The name stays because it is the right name for what the function does (it *drives* one `ℑΓ` and performs nothing else) and because `drive` is not a paper term under either option, so nothing is gained by changing it. If the owner prefers another name, the migration phase rewrites the call sites either way. |
| **OD-14** | `Realm` default labels | (a) `Realm()` anonymous; (b) `Realm(label)` for diagnostics | **(b), compared by identity only.** `explain()` and an error message both need to say *which* realm, and a label that never participates in equality cannot weaken the atom discipline of line 2930. |
| **OD-15** | `provided(fiber)` at Algorithm 5 Lines 19 and 25 | (a) the **dynamic** `dom(σ_n)` — the keys this fiber actually installed; (b) the **static** `p_n` — the component's declared provision | **(a).** Line 3216 is one line of prose — "returns the keys whose binding this fiber installed" — and *installed* is the dynamic reading; Definition 51 gives `dom(σ_n) ⊆ p_n`, with strict containment possible when a provision stage is conditional (which §5.2.1 line 3396 explicitly allows). The two differ only for such a component, and neither is wrong: a notify on a key never bound is harmless under `refresh`'s idempotence, while the static set makes Line 25's drain wait on dependents of a key this fiber never provided — wasted, and in a pathological composition a longer wait than the guard requires. **Two sentences of this cell were wrong and are corrected by §11.10.** The two readings differ for an *ordinary unconditional* provider as well, whenever it uses paper line 3279's withdraw-and-reinstall idiom: between the withdrawal and the reinstall `dom(σ_n)` is empty while `p_n` is not. And a theorem does distinguish them — Theorem 70(2)'s bracketing fails in that window, because Line 25's drain selects nobody. The ruling **stands at (a)** all the same: (b) does not close the window either, Line 25's realm half (`binding_test(_provided_realms(...))`) being read off the same empty store, so switching would cost fidelity to line 3216 and buy nothing. §11.10 records the window, the candidate closures and what each costs. **§11.15 closes the window**: the drain no longer reads either reading of `provided`. |
| **OD-16** | Can the typed dependency surface exist in this workspace at all? | (a) ship `Deps`/`Dependency` and let plugins write them only in `wiring.py`; (b) ship them and widen `cordis-in-wiring-only` so a plugin's value module may import `cordis.keys`-level names; (c) drop the surface and use `ctx[key]` everywhere | **The design ships it (a) and asks the owner to rule on (b); it does not pretend the constraint is absent.** §6.4 names Python's descriptor protocol `__get__` *by name* (lines 3819–3821) as the transparent-interposition primitive, so the port wants this surface. But the root gate's `cordis-in-wiring-only` (`pypeeker_rules/apps.py:185-201`) flags any plugin module other than `wiring.py` that imports `cordis` — "keep the value a plain library and bind it from the wiring" — and a `Deps` subclass has to be written beside the value it feeds. Under (a) the surface exists and is legal only in wiring, which is most of its value gone; (b) is a **cross-package** decision about the workspace's layering convention, not a `libs/cordis` one, so it is surfaced here rather than buried in a later migration task. (c) loses the one thing §6.4 asks for that `ctx[key]` cannot give: per-key static types. |
| **OD-17** | Should `Loader.apply` serialize against `patch_isolation`? | (a) no — the splice is two await-free blocks and L18's notify repairs every target; a transition in flight diverts and re-resolves (§2.7); (b) a runtime-wide lock held across Algorithm 7 | **(a).** (b) cannot be held across Line 9, because the transition it drives itself needs the store, so the lock would have to be released exactly where the window is — buying nothing for real contention and a deadlock for the naive version. (a) costs one spurious reload cycle in a narrow race, which is invisible at the endpoint and is all §4.4 Configuration (line 2960) and Theorem 80 claim. Flagged because the window is real and a reader who finds it should find this ruling rather than think it an oversight. |

---

## 7. Extensions beyond the paper — separate, off by default, built only if accepted

None of these is in the paper; each is listed with why it is worth having and what it costs.

| id | extension | why | cost / risk |
|---|---|---|---|
| **X-1** | ~~`settle`/`idle`/`shutdown`~~ — **moved into the core** (§1.10c, owned by U13) | Listing the barrier as optional was an error of all three candidate designs: every §4.3 property is stated at a quiescent state, so every unit whose acceptance names a quiescent check depends on it, and no unit was building it. The paper supplies `quiet(γ)` (Definition 53 eq. 49) as the *predicate* and Theorem 73 as the guarantee that it is reached, but no *barrier* — a genuine gap the port must fill, not an add-on. | What remains an extension is only `shutdown(grace)`'s **cancel-after-grace**, which is in tension with §4.4's "the rules never decline a deactivation" (line 2893) and is documented as a host escape hatch outside the calculus, never a lifecycle route. |
| **X-2** | an observation stream: `Runtime.events`, `Runtime.listen(fn)`, a typed `Event` per lifecycle transition | `--trace FILE` and `explain()` both need it, and a step trace is exactly what Definition 58 indexes — so an events stream is the natural place to *capture* the histories the invariants suite replays. The present package's failure isolation is the part to keep: a listener that raises is taken off, its error attached to the fiber that registered it, and an `observe-failed` event emitted, so a bad listener cannot corrupt a transition. | not in the paper at all. If accepted it is a unit over `registry.py` and `fiber.py`, which conflicts with U13's and U10's file ownership — so **decide before wave 4, not after**. The `trace.Trace` the port now ships is the natural capture target, which makes the conflict cheaper but not absent. |
| **X-3** | load-time cycle reporting over declared `(inject, provide)` | §6.5 says a dependency cycle "simply leaves the involved components permanently inactive" and that, unlike deadlock, "this condition is predictable from the dependency declarations alone, so a runtime **can** report it when components are loaded" — permissive, not mandatory. Definition 72's acyclicity is an **assumption** of both Theorem 73 and Theorem 80, and nothing in the runtime checks it, so a violation silently invalidates both. This was **defect (c) of the replaced package**: its `unsatisfiable()` compared declared `inject` against the union of other rows' declared `provides`, so a genuine A↔B cycle passed cleanly. A host's report of it is outside cordis: `cordis_helpers.unsatisfiable` builds up from the host's keys over the declarations, so it names every row of a cycle. cordis itself reports nothing. | the required behaviour (silent, forever inactive, no error) must **not** change — no special case goes into `refresh` or `notify`. This is a separate `Loader`-level report over a static graph, and §6.5 gives no algorithm, no timing and no interaction rule with the loader's order-free concurrent reconciliation. Recommend: build `calculus.acyclic` (U9, needed by the test plan anyway) and have the loader *report* a cycle at reconcile time, off by default. |
| **X-4** | an opt-in totality check: `dom(σ_n) = p_n` at L-Finish | Definition 76 is the hypothesis Lemma 77, Theorem 80 and therefore the loader's whole incremental strategy rest on, and nothing enforces it. A partially-provisioning component makes the structural support set strictly exceed the ACTIVE set, silently. | checking it at every L-Finish costs a set comparison per activation and would make a *legal* component (one that provisions conditionally — §5.2.1 line 3396 explicitly allows it) fail. Off by default, on in tests. |
| **X-5** | consumer-side structural contracts (§6.6) | §6.6 names interface drift and key collision as real, undetected gaps: satisfaction holds because `k ∈ dom(σ)`, while the bound value no longer matches the consumer's expectation. A `runtime.Protocol` check at **commit** time — the point `fiber.committed` is written — closes the consumer's side cheaply, and is the one place the port can do better than key identity. | §6.6 is explicit that a *unified* dependency model "remains an open problem", and that structural subsumption "becomes complex for behavioral contracts … and undecidable once parametric polymorphism introduces bounded quantification". A `runtime_checkable` Protocol check is shallow (names, not signatures) and must be advertised as such. The present package has this (`ContractViolation`), so dropping it is a visible regression — flag it. |
| **X-6** | key namespacing `K × P` (§6.6 (i)) | eliminates key collision by construction | couples the formal key space to an external package registry; §6.6 lists it as one of three mitigations none of which is part of the core. Not recommended now. |
| **X-7** | per-entry `inject` and the two-fiber deferral the TS reference uses | the reference implementation's `Entry` carries an `inject` field and an `outerFiber`/`innerFiber` pair so a module's *import* is deferred until the entry's dependencies are satisfiable | **not in Definition 81 at all**, and it works against lines 3409–3410 ("a dependency therefore constrains when a fiber activates rather than when its module is fetched and evaluated, so the loader loads modules concurrently"). Listed only so the owner knows the reference diverges here, and that the port follows the paper. |
| **X-8** | concurrent processing of `stale_entries` in Algorithm 10 | a large batch reloads faster | both loops are written sequentially and the paper says nothing about concurrency; the transaction's all-or-nothing rollback is easier to get right serially. Not recommended. |
| **X-9** | `ctx.perform(key, operation, arg)` — a `Context` method that applies Definition 29's lift | Definition 29 makes a coeffect a pair `(𝒱_k, 𝒜_k)` and eq. 31 gives `a_Σ(x)(σ)` as the sanctioned way a component moves a bound value; lines 1079–1080 say typing an operation of `k` on `𝒱_k` "is what confines it to the binding at `k`", and Definition 55, Lemma 57, Definition 56 and Theorems 43/47/68 all build on that confinement. With `ctx[key]` handing back the raw value, an author mutates it directly and confinement is neither typed nor checked, so for any **mutable** coeffect value the hypotheses of those theorems are silently unmet. | Table 2 lists no such `Context` member and the owner's ruling is that the public API is the paper's, so the port ships the types (`Operation`, `apply_operation`) and **not** the method. The gap is therefore a standing author obligation, written into the README's "What is not here" (U19) beside the unchecked inverse witness and the unchecked commutativity witness. Naming it there is the minimum; building X-9 is the owner's call and would be the one place the port adds to the paper's surface. |
| **X-10** | concurrent inverse application in `fiber.dispose` | line 3296's "`fiber.dispose` initiates a fiber's effects concurrently" | licensed only by Theorem 43, whose independence hypothesis is supplied and never checked (Definition 46, line 1461), and irreconcilable with Definition 18, Theorem 16 and the three LIFO prose statements. Off by default, per-fiber opt-in at most, and the §1.3 regression test is written so that turning it on unconditionally fails. |

### 7.1 Which of the surveyed defects the port closes by construction

| defect (present package) | status in the port |
|---|---|
| **(a)** an effect still mid-step when its fiber unloads has its undo pushed to a detached stack and lost (`runtime.py:101-111` vs `:541`) | **closed, structurally — one mechanism, not "twice over".** The accumulator is a cell the `arm` closure captured rather than a field re-read after an await; Line 4's guard-before-the-first-step means an effect begun on a torn-down context is *never applied* rather than applied-and-leaked; and **the `Context` holds no accumulator of its own**, reading the one on `self.fiber` (§1.10a), so Algorithm 1 Line 17's write and Algorithm 5 Line 26's `await fiber.dispose()` are the same slot and a nested `ctx.effect`'s inverse cannot be stranded. **The earlier "closed twice over" claim overstated it**, and the overstatement was the design's own, not the paper's: with the paper's two accumulator cells (Line 17 pushing a nested dispose immediately, Line 16 prepending `apply`'s own inverses as a block afterwards) the inverses are all *retained* but come out in the wrong order — every `apply` inverse before any nested dispose, rather than in creation order — so a worker's teardown can run against a pool its own `apply` inverse already closed. §2.5 names the single-sink deviation that actually closes it. Two residual cases are explicit errors rather than silent losses: `ctx.effect` on an already-UNLOADING fiber is a `DeadContext`, and a load's push from a *closed episode* onto a live accumulator is caught by the accumulator's epoch (§1.3) rather than by the state tag, which `fiber.ctx` outliving the episode would otherwise defeat. A leftover task's `ctx.effect` onto a live accumulator is not caught (OD-7). |
| **(b)** no per-effect dispose handle; a host that mounts and retires children accumulates dead undo callbacks | **closed, for free.** Algorithm 1 Line 18 returns a `dispose` for *every* effect — `ctx.effect`, `ctx.set` and (through its callback) `ctx.use` alike — so any one effect can be reverted in isolation without retiring the whole fiber. The present package only has this for `use`, as a special case. |
| **(c)** dependency cycles are not reported | **unchanged as cordis's behaviour (correctly so, per §6.5: silent and forever inactive), with a loader report available as X-3.** A host's check, `cordis_helpers.unsatisfiable`, does name a cycle's rows. `calculus.acyclic` lands in U9 because the test plan needs it; wiring it into a loader-time report is the owner's call. |
| **(d)** reload is not transactional (`loader.py:172-181`: sequential steps, no rollback, bookkeeping mutated before the await) | **closed for HMR, by Algorithm 10** — the backup/restore/rebuild-every-stale-entry transaction, all-or-nothing over the batch. **Not** closed for the loader's own `Loader.apply`: §5.2.1 claims only Theorem 80's *endpoint*, never transactionality, and the port does not claim more than the paper. If the owner wants `Loader.apply` transactional too, that is an extension and belongs here. |
---

## 8. Rejected critiques

Each issue raised in the review round above was checked against `paper.txt` or against this
repository before being applied. **None was rejected.** The three line citations the review
disputed (OD-3's "line 3830", §1.1/§1.8's "lines 2450–2456", §1.10a/§2.4's "Table 2 (line 3040)")
were each confirmed wrong by `grep` and corrected to **1830**, **2416–2419** and **3023**; the
remaining line citations in §0 and §2 were spot-checked against the file and are correct, with one
further off-by-one fixed (Algorithm 7's `Δ` is Line 4, at 3445, not 3444).

Two issues offered the design a choice of fix, and the ruling taken is recorded rather than left
implicit:

- **`decide_unload_exit`'s conflation of an iteration raise with a recovery failure** (§1.7, §2.9)
  could have been applied as a *stated ruling with its cost*. The design instead takes the first
  option and **distinguishes the two**, because line 2910 withholds re-entry from "an effect
  function that raised" and a `RecoveryFailed` from an inverse is not that; the cost is one extra
  field (`Origin`) on the fiber and one extra parameter on two pure decisions.
- **`NotProvided` and `NotTotal`** (§1.1, §3.3) could have been *deleted* until something raises
  them. The design instead takes the second option and **keeps them as declarations of the paper's
  preconditions** (Definition 20's `get` precondition and Definition 76), naming both in §3.3's
  `over-exposed-module-symbol` allow list with that reason. X-4 drops the `NotTotal` entry when it
  is accepted.

---

## 9. Final-review pass 1 — rulings taken (owner asleep; decided and recorded)

Nine findings from the final review were worked through. Seven were real and are fixed with a
regression test each, verified to fail without the fix; two carried alternatives the finding
itself offered, and the ruling taken is written here rather than left implicit. **Nothing was
rejected as unreal.** The rows below supersede the earlier text they name.

### 9.1 Algorithm 7's ρ' is resolved for planning (blocker)

`Loader.patch_isolation` handed `composition.plan_isolation` the entry's **bare** `isolate`
overlay as ρ' while handing it ρ **resolved**, so `coeffects.realm_of` answered
`key.own_realm` for every key the overlay did not name. For a key an **ancestor** isolates and
the new overlay does not (an entry dropping its own selector), Line 4's Δ reported a move to a
realm no context in the composition resolves, Lines 10-14 spliced the live binding there, and
Line 17 filtered against that wrong `s₂` — leaving the provider ACTIVE at an unreachable realm
and its dependents INACTIVE with `committed = None`, **with the composition quiet**. That
falsifies Theorem 80's endpoint claim, which is §2.7(1)'s sole justification for shipping the
fast path at all.

**Ruling.** ρ' is resolved the same way ρ is, **as the planning argument only**:
`resolved_new = {k: realms.get(k, record.on.realms(named)[k]) for k in named}`, passed as `new`
to both `plan_isolation` passes. `record.on` is the context the frame was derived from, so
`on.realms(named)` is exactly what the frame resolves once its own overlay stops naming the
key. Line 8's write and `record.realms` keep receiving the **bare** overlay: writing the
resolved table onto the frame would freeze the ancestor's current realm into the entry's own
overlay and destroy eq. 64, which §1.4 and §2.7(3) rest on. No branch is added — with ρ'
resolved the inherited edit yields Δ = ∅ and the existing early return clears the overlay with
zero transitions, which is §1.13(5)'s ruling finally true in the inherited case.
Pinned by `..._loader.py::test_patch_isolation_equals_revision_for_an_inherited_realm`, which
is the nested case `test_patch_isolation_equals_revision` lacked (a top-level entry inherits
nothing, so bare and resolved coincide there by accident).

### 9.2 Algorithm 1 Line 15 is bounded — `engine.DISPOSE_GRACE` (blocker)

An armed `ctx.effect` whose iterator never finishes — §1.10c's own "canonical plugin shape:
yield the inverse, then loop until cancelled" — made `arm`'s `recover` block for ever on
`await asyncio.shield(task)`, so Line 16 never ran: Algorithm 5 Line 26 hung, the fiber stayed
UNLOADING, `settle()` never returned, `remove` refused, and every inverse **behind** that
handle in the fiber's one LIFO chain (`ctx.set`'s withdrawal among them) was stranded. Only
`shutdown`'s cancel-after-grace recovered it. `Loader.revise`/`disable` and `hmr.reload_modules`
inherited the hang.

**Ruling: bound the wait and cancel on expiry, rather than cancel outright.** The paper gives
no number because Line 15 is an unqualified "await" over a model in which every step
terminates; in an asyncio port Line 15 and Theorem 73(2) cannot both hold unqualified, and
§1.10c's plugin shape is a step that never terminates by construction. So:

- `engine.DISPOSE_GRACE = 1.0`, **`Runtime.shutdown`'s own default grace** — the same trade-off
  against the same hazard, and a teardown that already accepts cancel-after-one-second from
  `shutdown` gains nothing from a second, different number.
- `arm` gains a keyword-only `grace: float = DISPOSE_GRACE`. The wait is `grace`, then
  `task.cancel()`, then `grace` again (an effect may swallow the cancellation, and the second
  bound is what keeps even that from blocking Line 26 for ever). The existing
  `finally: await mine.run()` and the `task.cancelled()` discrimination are unchanged.
- **Cancel-outright was rejected**: `..._engine.py::test_dispose_awaits_effect_in_flight` pins
  the paper's Line 15 for a step that *does* finish — `armed = False` trips the guard only at
  the next step boundary, so an in-flight step must run to its end and yield its inverse.
  Cancelling ahead of the wait loses that for no gain, since the bound already closes the hang.
  `..._engine.py::test_a_step_finishing_inside_the_grace_still_contributes_its_inverse` is the
  guard against that over-correction.
- **The cost, taken deliberately:** an interrupted step contributes no inverse of its own, so an
  **untracked** side effect of that one step is lost. Everything it installed through
  `ctx.set`/`ctx.effect` is still reverted, because those push synchronously at call time — the
  same exposure `shutdown`'s cancel-after-grace already accepts.
- `grace` lives on `arm` **only, not on `ctx.effect`**. Threading it through would change
  `model.ContextLike.effect`, which §1.9 and §1.10a fix and which every implementor and test
  double annotates against, for a per-effect knob nothing yet needs. A host that needs a longer
  bound for one effect calls `arm` itself. **Open for the owner**, recorded rather than taken.

Pinned by `..._engine.py::test_dispose_abandons_a_step_that_never_finishes` and, at the fiber
level, `..._lifecycle.py::test_a_background_effect_cannot_wedge_the_unload`.

### 9.3 `EffectAbandoned` — a new public name (§1.1)

§1.1's fixed error list gains one member, because §2.9 requires the abandonment of 9.2 to be
*reported* and there was no channel for it: `EffectAbandoned(label, reason, grace)` in
`cordis.errors`, re-exported from `cordis/__init__.py`. It is raised out of `dispose` after the
unwind, so `effects.lifo` collects it into `RecoveryFailed` and still runs the inverses behind
it, and `Runtime.unload` records it as the fiber's `"recovery"` outcome — the same route §2.9
gives a raising inverse, with no new mechanism.

### 9.4 `divert`'s three writes are all-or-nothing (major)

`Runtime.divert` wrote `fiber.target`, `fiber.state` and then created the transition task, so a
`spawn_transition` failure left the fiber permanently mid-transition with `inertia = None`. The
public route is synchronous: `Fiber.retire()` → `refresh` → `divert` → `asyncio.get_running_loop()`,
which raises in any thread with no running loop — a TUI or watcher thread calling `retire()`, or
a `retire()` after the loop that loaded the fiber closed. From there `await fiber` busy-spun at
100% CPU, `refresh` answered "none", `remove` refused, `shutdown` could not clean it, the
binding stayed in the store and its inverses never ran — while `settle()` returned, because the
quiescence count was never raised.

**Ruling.** The task is created first and the three writes follow, in each branch; the `"record"`
branch keeps writing `fiber.target` unconditionally, which is Line 4. The reordering is
unobservable on the success path (the block is await-free and `Runtime.spawn` creates its task
with `eager_start=False`, so the coroutine does not run until the next loop iteration, whatever
task factory the host loop has). That argument is not the loop's default to make: under
`asyncio.eager_task_factory`, which Textual sets, a transition ran to its end inside
`create_task` and the writes below then left its fiber LOADING with nothing in flight. With
nothing written on failure, a later
`notify`/`refresh` can still take the transition — `retired` is already ⊤ and the recorded
target is still the stale non-⊥ one, so `decide_refresh` answers "unload" again — and that
recovery property is the reason for the ordering. The same ordering is applied in `reload`'s
`except BaseException` handler for one rule rather than two, though it is unreachable there: a
running coroutine always has a running loop. Pinned by
`..._lifecycle.py::test_a_failed_spawn_leaves_divert_having_written_nothing`.

### 9.5 `Key.own_realm` carries the key's own name (§1.2)

**This supersedes §1.2's row (and §1.4's and `keys.py`'s wording) on the diagonal being
unlabelled.** `field(default_factory=Realm)` drew `Realm("")` and `Realm.__repr__` omits an
empty label, so **every realm in the common, un-isolated case** rendered as a bare
`<realm #10a4f6fb0>` — and an `AlreadyProvided` or `ProvisionConflict` about such a key named a
realm the reader could not identify, which is the one failure mode §1.2's labelled `repr`
exists to prevent. It is not a paper divergence: line 2930 makes a realm an atom related by
nothing but equality, and OD-14 already settles "label for diagnostics, identity for equality".

**Ruling.** `Key.__post_init__` writes the key's name onto the realm **already in the field**
(`if not self.own_realm.label: self.own_realm.label = self.name`) rather than replacing the
field with `Realm(self.name)`. Equality is identity, so swapping the object would change what
`coeffects.realm_of` answers for a realm a caller handed in; `Realm` is a plain slotted class,
so this needs no `object.__setattr__` on the frozen `Key` and `realm_of` stays a pure read. A
realm passed in already labelled is left exactly as it is. Nothing is otherwise changed: the
field is still `compare=False`, still drawn per *object*, so two separately-written `Key("db")`
still hold **distinct** realms and "one `Key` object per name, shared" is still load-bearing.
One visible consequence: a label-keyed store projection now reads an un-isolated `db` as
`("db", "db")`, and `test_cordis_loader.py`'s `bindings` docstring says so. Pinned by
`..._keys.py::test_the_diagonal_realm_carries_the_keys_own_name` and
`::test_a_realm_handed_in_already_labelled_is_left_alone`.

### 9.6 `test_key_collision_is_real` now exists (§4.1)

§4.1's **§6.6 negative** row named a test that did not exist. It does now, in
`..._keys.py`, asserting the three parts of "the model does not prevent it": the link is nominal
(two independently written `"db"` keys are one key), `σ ⊧ d` is `k ∈ dom(σ)` and is handed no
value at all, and `Key` carries no namespace, version or contract to discriminate on — which is
what makes the second unfixable without X-5 or X-6. The two keys are annotated `Key[Any]`
deliberately and that is the paper's own framing, not a weakened test: line 3873's `𝒱_k`
guarantee holds "within a single compilation unit", and written as `Key[str]`/`Key[int]` in one
file mypy refuses the comparison outright — which is that in-unit guarantee doing its job and
exactly what two independently built packages do not have.

### 9.7 The four defensive catches are narrowed, not dropped (minor)

`registry._parent_fiber`/`_resolved_realms`/`_tags_of` and `context._realms_of` caught bare
`Exception` and answered "no parent" / "isolates nothing" / "no delimiter", so a genuine fault
in a foreign `ContextLike` silently decided Algorithm 3's candidate set, `target_view`'s realm
resolution, `composition.affected`'s ownership test and `plan_insert`'s disjointness check
instead of surfacing.

**Ruling: narrow each to `except AssertionError`, and keep the `try`.** The finding offered
dropping the `try` in `registry.py` outright; that is **rejected**, because `Fiber.parent`
raises `AssertionError` *by design* for the root marker — it is how Algorithm 6's frame walk
ends without a root predicate on either protocol (`fiber.py`'s own docstring says so) — and
`Fiber.ctx` raises it for a row whose Algorithm 4 Line 8 never ran, which `use`'s eager check is
a precondition over and not a consistency audit. `AssertionError` is the only exception either
property raises, so narrowing achieves the whole of what the finding asks with no live route
lost. The `model.FiberLike` predicate variant the finding also offered is rejected as well: it
ripples to every implementor and test double for no gain. Pinned by
`..._context.py::test_a_broken_realm_table_surfaces_instead_of_reading_as_no_isolation`, which
asserts both halves — a half-built row still projects a `Claim` without raising, and a *broken*
realm table propagates.

### 9.8 Algorithm 7 Lines 10-14 are reachable and now tested (minor)

`Loader._splice`'s body was never executed by any test, so the one rule the method exists for —
Line 12's `not store[s₂]` read against the store the splice is **building** — was unverified.
The method's own docstring conceded the cause and the finding offered deleting `_splice` and
`plan_splice`'s shell call as the alternative.

**Ruling: the loop is reachable, so it is tested rather than deleted.** The shape that reaches
it is the one the docstring already names — a provider that does not reinstall at `ρ'` — and it
is writable: a component that calls `ctx.isolate(k, s₁)` itself overrides `ρ'` and reinstalls at
`s₁`, so Line 10 finds the old slot occupied and the new one free. Reassigning **two** keys onto
**one** shared realm then makes the two moves collide at a single destination (`Store` is keyed
by realm alone), and the second is skipped rather than clobbering the first. Pinned by
`..._loader.py::test_splice_moves_the_binding_and_skips_a_filled_destination` (the catalogue
component `pin_two`); the skip branch was confirmed reached by instrumenting it to raise.
Deleting the loop is **rejected** — it is paper-faithful and a coverage gap is not a reason to
drop a mechanism, and it is now not a gap.

### 9.9 Accumulator retention — one half fixed, the rest open (minor)

**Fixed.** `Runtime.shutdown` ran the root marker's accumulator without resetting it. The marker
is not in `rows()`, so no `unload` ever reaches it: the chain the teardown had just consumed
survived it, and with it the epoch that tells a closed episode from a live one, so a leftover
background task could still push onto a chain nothing would ever run again. `shutdown` now calls
`self._marker.dispose.reset()` in a `finally` — Algorithm 5 Line 27 for the one row that never
unloads. Re-running that chain would in fact have been inert (every entry is an `arm` handle and
those are at-most-once, measured), so this is the retention and the epoch, not double
application. Pinned by `..._lifecycle.py::test_shutdown_resets_the_markers_accumulator`.

**Confirmed and NOT fixed — this is the open item of pass 1.** A parent's accumulator keeps one
entry per `ctx.use` for the life of that parent, and the `retire` closure in `Context.use` closes
over the `Fiber`, which holds its `Context` and its `apply_for` closure, which holds the entry's
whole `config`. So `Runtime.remove` does not release the row. Measured: 501 `use` → `retire` →
`remove` cycles with a 50 KB config leave **502 live `Fiber` objects, 502 live `Context`
objects, a root chain of 501 entries and ~53 KB retained per cycle** — growth that tracks the
payload, not a cordis constant.

Two routes were considered and **neither was taken**:

- *`Accumulator.discard(inverse)` + `arm` dropping its own `dispose` entry once `recover` has
  finished* (the finding's headline). This is correct as far as it goes — a completed disposal
  is semantically the identity, `lifo` reads `self.chain` once so a concurrent discard cannot
  perturb an in-flight unwind, and it would flatten the `ctx.effect`-churn case. But it does
  **not** touch the measured bytes: the `dispose` closures are 144 bytes each (211 KiB over the
  501 cycles), ~0.4% of what the probe attributes to the retained configs, and the entry whose
  closure pins the row is a *different* entry from the one `arm` would drop. Shipping it as the
  fix for this finding would report a 144-byte change as closing a 53 KB leak. **Taken at
  §11.1 — but only *together with* the `remove` half, which is the one that reaches the bytes.**
- *`use`'s inverse holding the uid and looking the row up, or `remove` nulling the record the
  closure needs.* This targets the right object, and `HostLike` has no row-by-uid read, so it is
  a protocol addition. The weak-reference variant is worse than it looks: it makes the
  retirement of a child depend on GC timing, and Definition 52 makes that inverse **be** the
  O-Retire. Weakening the one operation that takes a fiber out of service, unilaterally, is not
  a call to make while the owner is asleep.

**The pass-1 ruling was: report it, do not fix it in pass 1.** The growth is bounded per
mount/retire cycle and bites only a long-lived host that churns rows; §1.13 already records the
list growth as an accepted cost, and the delta this finding names — that the list's elements
keep dead rows, their contexts and their configs reachable — is now on the record with numbers.
The owner's call is which of the two routes above to take.

**CLOSED at the close-out pass; §11.1 carries the ruling and supersedes the two paragraphs
above.** The owner's stand-in took **both** routes, in the one combination that needs neither a
weak reference nor a row-by-uid read: `Accumulator.discard` by *identity* is the shrinking
operation, `engine.arm` drops its own entry once Line 16 has run (the `ctx.effect`-churn half),
and **`Runtime.remove` drops the entry `Context.use` pushed**, on the premise that a retired
fiber's O-Retire inverse is the identity — so the entry that pins the row is dropped by the rule
whose premise makes dropping it sound, rather than by the handle. The route pass 1 rejected
("`use`'s inverse holding the uid and looking the row up") is still rejected and is not needed:
the entry is reached from the row itself (`FiberLike.enrolment`), so no `HostLike` member and no
GC-dependent behaviour is added. §9.9's measurement now reads **0 entries on the root's chain
and 1 live `Fiber`** (the marker) over the same 501 cycles. §1.13's "accepted cost" row on
`Loader.revise` is superseded for the removal path: a revision's previous entry is released by
`revise`'s own `runtime.remove`, so the marker's chain no longer grows by one per revision.

## 10. Final-review pass 2 — rulings taken (owner asleep; decided and recorded)

Eight findings. **Four were real and are fixed** (three blockers and one major), each with a
regression test verified to fail with its own fix reverted and nothing else; **three were
test-coverage gaps on correct code** and are closed by the tests they asked for; **one is
rejected on its code half**, with the reading it was really about recorded instead. The rows
below supersede the earlier text they name.

### 10.1 Lines 19 and 25 read the realm the provider *provides at* (blocker)

Algorithm 5 Lines 19 and 25 notified with `realm_test(fiber.ctx.realms(...))`, i.e. Algorithm 3
Line 5's realm half read against the **provider's own** table. A provision installed through a
derived context — `ctx.isolate(k, r).set(k, v)` inside `apply`, which §9.8 blessed and the
loader's `pin_two` uses — sits at `r` while `realm_of(fiber.ctx.realms, k)` is still
`k.own_realm`, so the candidate filter rejected exactly the dependents that hold the binding.
Three consequences, all reproduced before the fix:

1. **Line 19 never activated such a dependent.** It stayed INACTIVE for ever with a satisfied
   environment and `quiet` true — Theorem 73(1) falsified at a reachable state, silently. Any
   provider that `set`s and then awaits before yielding (connect, bind a port) reaches it.
2. **Line 25 never drained one**, so the provider's inverses ran before the dependent's
   teardown: the guard on L-Unload / Theorem 70(2) inverted, which is what paper lines
   1852-1856 say the guard exists to prevent.
3. **O-Insert's disjointness premise is read at the same wrong realms**, so two components each
   providing one key in *different* self-chosen realms are refused with `ProvisionConflict` —
   a composition §4.4 Isolation explicitly admits ("two fibers providing one key in different
   realms provide different pairs", line 2928).

**Ruling.** The provider's realm for a key is **the realm the context that issued the binding
resolves it to** — `Impl.ctx`, which §1.2b already keeps for Algorithm 7 Line 7 — and Lines 19
and 25 take that reading through `registry._provided_realms` + `decisions.binding_test`
(paper line 3293's own prose: "notify admits a dependent only when its declared key resolves to
the same realm symbol as **the provider's**"). It is also the table `Context.set`'s own notify
already compares against, so the three notification sites now share one definition.
`Runtime.notify`'s default `realm_test` is untouched: a `ctx.set` notifies from the issuing
context, where it is right by construction. (1) and (2) close; `provided` keeps its key-set
form for `Runtime.remove`'s premise. Pinned by
`..._lifecycle.py::test_line_19_notifies_at_the_realm_the_binding_sits_at`,
`..._lifecycle.py::test_line_25_drains_the_dependents_of_a_self_isolated_binding` and
`..._decisions.py::test_binding_test_reads_the_realms_the_provider_provides_at`.

**Two things that reading is not, each because the alternative breaks something measured.**

- **Not the store slot the binding sits in.** Inside Algorithm 7's window the two differ on
  purpose: Line 8 rewrites the entry's ρ' *before* Line 9's transition precisely so the
  old-realm dependents are not drained on, Line 18's batched `affected` notify being what
  reaches them (§2.7). Taking the slot made `loader.apply` wait for a dependent Algorithm 7
  means to divert, and `..._loader.py::test_splice_against_a_transition_in_flight` deadlocked
  on it — measured, not argued. The issuing context's *current* table gives the new realm
  there (eq. 64: an ancestor's later `rewrite` is visible through a context derived before it)
  and the installed realm everywhere else.
- **Not a refusal in `Context.set`.** The finding's own recommendation was to make `set` refuse
  a key whose resolved realm differs from the fiber's own, which is §4.4 Isolation read
  literally ("realms fixed at a fiber's insertion ... the reading stops at `isolate` itself").
  **Rejected**: it outlaws the `pin_two` shape §9.8 deliberately blessed — the only shape in
  the port that reaches Algorithm 7 Lines 10-14 under OD-12(a) — so taking it would mean
  deleting a green test to make a fix pass. A pass-1 ruling with a test behind it outranks a
  paper sentence about what the *calculus* models, and the port's own deviation here is already
  named (OD-12(a) rewrites `d_n`/`p_n` on a live fiber under the same Lemma 59 exemption).

**(3) is NOT fixed and is a documented over-refusal.** O-Insert's premise is checked before the
fiber exists and before it has installed anything, so the realm a fiber will *choose* is not
knowable there; reading `_claims` from the store instead would contribute **no** claim for a
fiber that has not installed yet and two fibers declaring one key at the diagonal would both be
admitted, which is disjointness failing where it is load-bearing. The supported route for the
admitted composition is to put the realm on the fiber's **own** context —
`ctx.isolate(k, r).use(component)` with a plain `ctx.set` — which `_realms_of` reads and which
admits two tenants with their own dependents (verified). A component that chooses its realm
inside `apply` is therefore one provider per key per composition, and the refusal names
`isolate` as the route.

### 10.2 A fiber is not its own dependent (blocker)

`k ∈ d_n ∩ p_n` is legal — eq. 50 quantifies over `m ≠ n`, so self-reliance is not expressible,
and `decisions.relied` already carries that conjunct — but Line 5's two conjuncts both held of
the notifier itself, so `Runtime.unload` put the unloading row in its own drain and `gather`
awaited the task it was running in. Measured: UNLOADING for ever, `settle()` and `await fiber`
never returning, `remove` refusing, the bindings left in the store, the inverses never run, and
the only escape `shutdown`'s cancel-after-grace, which (§10.3) discarded the same chain unrun.

**Ruling.** The notifying fiber is excluded **from the drain, not from `notify`**: Algorithm 3
is over every live fiber and `refresh` on the row itself is the no-op Line 3 answers; it is the
*await* that is wrong. `dependents` is now `refreshed` minus the row's own uid. **No new
refusal** is added at `authoring.component` or `Component`: `inject ∩ provide` carries no paper
premise against it, and inventing one would be an extension (§7's rule) rather than a fix.
Pinned by `..._lifecycle.py::test_a_fiber_is_not_its_own_dependent`. One honest note on that
test: §10.1's fix removes the `isolate`-based route to self-inclusion (a fiber's declared realm
and its self-chosen install realm now differ, so it is no longer its own candidate), so the
test forges the one state that still reaches it — a binding of a declared key at the realm the
fiber declares it at — with `commit`, which is the device
`test_a_lost_reload_race_still_reaches_active` already uses and for the same reason.

### 10.3 A cancelled drain still runs Line 26 (blocker)

A `CancelledError` arriving while `unload` was in Line 25's drain was caught by the outer
handler, which skipped Line 26 (`await fiber.dispose.run()`) entirely — while the `finally` ran
Line 27's `reset()` anyway, emptying the chain and bumping the epoch. The fiber's whole inverse
chain was discarded unrun, its `ctx.set` withdrawals included, with the row reading exactly like
a clean teardown (INACTIVE, retired, chain empty, no outcome). Reached by the documented public
route, `Runtime.shutdown`'s cancel-after-grace, at its default grace — so Corollary 69 and OD-6
("nothing installed is unrecoverable") failed at a state one public call reaches, and two
written claims were false: `shutdown`'s own docstring ("that fiber still UNLOADING, which is an
honest report rather than a silent half-teardown") and §9.2's "Everything it installed through
`ctx.set`/`ctx.effect` is still reverted, because those push synchronously at call time". Both
are true again.

**Ruling.** Line 25's drain gets its own `except asyncio.CancelledError`, which records the
cancellation and **falls through** to Line 26 instead of jumping to the outer handler; once
caught, the task may await again and `effects.lifo` handles any further cancellation per inverse
(the cancellation landing *inside* Line 26 was already correct). The cancellation is still
re-raised at the end, unchanged (OD-6). Line 27's `reset()` is now conditional on Line 26 having
run, so a chain that was never applied stays on the fiber with its epoch intact rather than
being emptied — **this half is defensive and deliberately unpinned**: with the fall-through in
place, the only way to skip Line 26 is a cancellation delivered in the await-free window between
the two, which no public call can schedule, and making `reset()` unconditional again leaves the
whole suite green. It is kept because discarding an unrun chain is the failure mode this row is
about. Pinned by `..._lifecycle.py::test_a_cancelled_drain_still_runs_the_inverses`.

### 10.4 `invalidate_caches` removes the cached bytecode (major)

Algorithm 10 Line 2 cleared `sys.modules`, the parent attributes, `linecache` and the finder —
but not CPython's bytecode cache, which is the one that decides what *runs* (`linecache` only
affects how a traceback renders; `importlib.invalidate_caches()` clears finder caches). A `.pyc`
is validated against the source's mtime **truncated to whole seconds** and its size, so two
saves inside one second at the same length — what a watcher-driven loop with
`HmrConfig.debounce_ms` of 100 produces, and what a coarse-mtime filesystem widens — re-import
the pre-edit code and the reload reports a successful swap of code that did not change.
Reproduced end to end through the real engine: a good `v1`→`v2` edit came back up as `v1`.

**Ruling.** Each evicted module's cached bytecode is removed beside the `linecache.checkcache`
that was already there: `Path(importlib.util.cache_from_source(origin)).unlink(missing_ok=True)`
under `contextlib.suppress(OSError, ValueError)` — `ValueError` because `cache_from_source`
raises it for an origin that is not a source path (an extension module, a frozen origin) and one
`.so` in a plan would otherwise take the reload down, `OSError` for a `__pycache__` this process
may not write. Neither is required for the re-import. The hazard was previously handled in a
*test fixture* (`tests/test_cordis_hmr.py`'s `workspace` sets `sys.dont_write_bytecode`), which
is what hid it: cordis is a library and cannot assume its embedder's bytecode policy. Pinned by
`..._hmr.py::test_the_bytecode_cache_cannot_serve_the_pre_edit_code`, the one test there that
does **not** take that fixture; it forces the mtime collision with `os.utime` and an equal-length
edit rather than racing for it.

### 10.5 §9.4's "in each branch" is now pinned in each branch (minor, test coverage)

The implementation was correct. `test_a_failed_spawn_leaves_divert_having_written_nothing`
reaches `divert` only through `Fiber.retire()`, i.e. the `"unload"` branch, so Lines 6-8's own
ordering was unverified and reverting it left the suite green. The `"load"` branch's public
synchronous route is the two steps `Context.set`'s callback takes — `commit` a binding and
`notify` — from code with no running loop. Pinned by
`..._lifecycle.py::test_a_failed_spawn_writes_nothing_on_the_load_branch_either`; §9.4's claim
now reads true of both branches rather than of one.

### 10.6 `reload`'s early return takes no L-Begin, and the epoch says so (minor, test coverage)

The implementation was correct. The `live != target` disjunct of `reload`'s guard could be
deleted with the whole suite green: without it `fiber.committed` is written against the stale
providers, `execute`'s entry guard is already false so `apply` still never runs, and
`decide_reload_exit` chains an UNLOADING/reload that reaches ACTIVE at the new target — every
assertion of `test_a_lost_reload_race_still_reaches_active` holding either way. The one
observable difference is the vacuous episode's `fiber.dispose.reset()`, so that test now asserts
`reader.dispose.epoch == 0`, which is the guard's whole content: no L-Begin, so no episode to
tear down.

### 10.7 Lemma 59 clause (2) is held to the same standard as the others (minor, test coverage)

The implementation was correct, and the gap was in the shape of the assertion rather than in a
write: `_lemma59` checks `writes ⊆ table1(rule)`, and a subset check cannot fail when its left
side shrinks, so deleting the `"committed"` column from `trace._cells` left the suite green while
`_lemma59`'s docstring rests clause (2) entirely on that column being present.
`test_the_per_step_check_discriminates` gains a fourth case — an L-Leave whose fiber's `ω` moves
— beside its cases for clauses (1), (4) and (5), and asserts the write inventory and Table 1 row
it turns on.

### 10.8 `Context._failed`'s divert stays; Table 2's "target set to ⊥" is superseded (minor)

The finding is right that the port's two failure routes disagree with each other and with Table
2's failure row: `Context._failed` diverts to ⊥, while `reload`'s `chain_unload` arm records the
outcome and leaves `fiber.target` as it stands. Both states are quiet and both withhold
re-entry, so nothing downstream breaks.

**Ruling: the reading is recorded, the suggested code change is rejected — measured, not
argued.** Table 2's "the error recorded on the fiber, with its target set to ⊥" (line 3031) is
superseded by paper line 2911's "`quiet` admits a failed fiber whatever its target view" and by
R-H: a failed fiber keeps recording the target Line 4 recomputes, and that is what
`test_a_failed_fiber_keeps_recording_its_target` pins. Having `_failed` call `host.refresh`
instead of `host.divert(fiber, NoTarget)` was tried: for a raise that lands **after** the fiber
is ACTIVE, `refresh` recomputes a target equal to the committed one, `decide_refresh` answers
`"none"`, and the fiber stays ACTIVE holding its bindings and carrying an error — §4.4's "arrives
at `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` having installed nothing" falsified, which is the exact wave-5 regression
`_failed`'s write order exists to prevent. Three tests fail under it
(`..._context.py::test_an_armed_raise_reaches_the_fiber`,
`..._lifecycle.py::test_armed_effect_raise_fails_the_fiber`,
`..._lifecycle.py::test_armed_effect_raise_tears_the_fiber_down`), so the divert is load-bearing
and the asymmetry with `reload`'s arm is the one §4.4 licenses.

## 11. Close-out pass — rulings taken

Eleven findings over three rounds: §11.1-11.2 from the first, §11.3-11.7 from the review round
that followed, §11.8-11.11 from the round after that. Every one is fixed or, where it is left
standing, measured and scoped here. Each regression test was verified to fail with its own half
of the fix reverted and nothing else.

### 11.1 O-Remove releases the row it unregisters (§9.9's open item, closed)

**The defect.** `Context.use` pushes one entry per call onto the **parent's** accumulator — the
`arm` handle whose recovery is the child's O-Retire (Definition 52) — and that handle's closures
reach the child `Fiber`, its `Context` and, through `fiber.apply`, the entry's whole
configuration. The entry stood for the life of the parent, so `Runtime.remove` unregistered the
row without releasing it: 501 `use` → `retire` → `settle` → `remove` cycles with a 50 KB
configuration left 502 live `Fiber`s, a root chain of 501 entries and ~53 KB each. That is the
defect class that motivated the rewrite — a host whose undo stack grows per mount/retire — so it
could not ship.

**The ruling (the session owner's stand-in).** O-Remove's premise includes `τ_n = ⊤`, and once a
fiber is retired its O-Retire inverse is the identity: `retired` is monotone (Lemma 59(5)), `τ`
is already ⊥, so §2.4's closure's two writes change nothing, and the handle around them is
at-most-once. **So at O-Remove the parent's entry for that child may be dropped without changing
any semantics.** Three code changes realize it, with the decision kept pure:

1. `effects.without(chain, inverse)` — `φ` minus one entry, **by `is` and never `==`** (a
   component-supplied inverse may carry an `__eq__` of its own, and dropping the wrong entry
   loses an undo, which OD-6 forbids), total, and returning the same `chain` when nothing
   matches. `Accumulator.discard` is its one-line imperative half and is in the purity budget
   through `Accumulator`'s existing entries. It is re-exported from `cordis/__init__.py`, which
   is also what exempts it from `over-exposed-module-symbol`.
2. `engine.arm` discards its own `dispose` from the caller's accumulator in a `finally` around
   Line 16, so it runs on the raising paths too (`RecoveryFailed`, `EffectAbandoned`, a
   cancellation): the recovery has *completed* in all three, the handle is `idΓ` from then on,
   and the raise still reaches whoever awaited the handle. This is the `ctx.effect`-churn half
   §9.9 also describes. The duplicate report a parent's later teardown used to make — awaiting a
   completed handle re-raises its stored failure — is gone, deliberately: it is a second report
   of a failure already delivered, not a second failure.
3. `Runtime.remove` drops the entry as part of **its conclusion**, after every premise has held
   and the row is out of `_rows`. The entry is reached from the row itself: `FiberLike` gains
   `enrolment: Dispose | None`, which `Context.use` writes and `remove` clears. A field is the
   smallest surface on which the one writer and the one reader meet (`use` holds the fiber only
   as a `FiberLike` and `remove` receives one), and clearing it is half the release — the
   handle's closure chain reaches back to the fiber, so the write is what lets the row go by
   reference count rather than only by the cyclic collector.

**Four hazards, each decided and pinned.**

- **Ordering.** The release is O-Remove's conclusion, never its prologue: a `remove` that
  refuses on an unmet premise leaves the entry exactly where it is, because a live row with no
  inverse to retire it is Lemma 62(2)'s vestige — the thing §2.4's re-check-then-insert split
  exists to prevent (`..._lifecycle.py::test_a_refused_remove_leaves_the_retirement_entry_in_place`).
- **The epoch.** `discard` carries no `epoch` and needs none, and `arm` gains no epoch channel
  (its Line-17 ruling stands unchanged). `reset` empties the chain as it bumps the epoch and
  every `arm` pushes a freshly built closure, so an entry of a closed episode is **absent** from
  the live chain: a stale discard is inert by identity rather than by a comparison. A refusal
  would be worse than inert — a `remove` whose parent has since reloaded would raise where it
  must simply find nothing
  (`..._effects.py::test_a_discard_from_a_closed_episode_cannot_touch_the_live_chain`).
- **An unwind in flight.** `run`/`lifo` read the chain once and iterate the tuple they were
  handed; `discard` rebinds the field to a new tuple, so every inverse the chain held when the
  unwind started still runs, in order
  (`..._effects.py::test_a_discard_during_an_unwind_does_not_perturb_it`).
- **No weak references and no GC-dependent behaviour.** Nothing about a fiber's retirement
  depends on collection timing; the tests call `gc.collect()` only because a `Fiber` and its
  `Context` hold each other, which is Algorithm 4 Line 8 and not what is under test.

**Proof.** `..._lifecycle.py::test_remove_releases_the_entry_ctx_use_pushed` runs 300
use → retire → settle → remove cycles with a 50 KB configuration and asserts, through the public
surface alone (`FiberLike.dispose.chain`, `FiberLike.enrolment`, a `weakref` per child), that
the parent's chain holds one entry while one `use` is live and none after, and that no child
survives. `..._engine.py` pins the handle's own half three ways, including 400 arm/dispose turns
over one cell. `..._loader.py::test_revision_cycles_release_the_rows_they_remove` and
`::test_disable_and_enable_cycles_release_the_rows_they_remove` pin the loader's route, which is
the one a host runs and which reaches the release and not the handle's self-discard: `_retract`
retires with `fiber.retire()` and never disposes the `ctx.use` handle. Reverting (3) fails four
tests; reverting (2) fails four; nothing else changes either way.

**The third route needed no machinery, and that is now pinned rather than assumed.**
`Loader._leave` follows a `divert(⊥)` that does not retire the parent, so the children of the closed episode are
dropped while their entries sit on a chain Algorithm 5 Line 27 has already emptied wholesale. No
discard is reached there at all, and the rows are released anyway;
`..._lifecycle.py::test_reloading_a_parent_in_place_releases_the_children_of_the_old_episode`
writes that composite out against `Runtime` and says in its docstring that it passes with the
release reverted, so it is not mistaken for its regression test.

**Two consequences for tests that already existed, both checked rather than assumed.**

- §9.9's *fixed* half — `shutdown` resetting the marker's accumulator — is still pinned, but
  now by **one** of its assertions rather than two. Every entry on the marker's chain is an
  `arm` handle, and a handle now drops its own entry as its recovery completes, so the chain is
  empty by the time Line 27 is reached whether or not `shutdown` resets it; the **epoch** is
  not, since nothing but `reset` bumps it. `..._lifecycle.py::test_shutdown_resets_the_markers_accumulator`
  was re-verified by reverting that `reset()` alone and still fails, on the epoch assertion and
  the stale-push refusal behind it. Its comment says so at the line.
- `Runtime.insert` has exactly one caller in the package — `Context.use`'s callback — so every
  row a `Runtime` holds carries the entry that retires it, and `remove`'s `enrolment is None`
  branch is unreachable for a row this package registered. It is kept because `insert` is a
  public `HostLike` member and the root marker, which is not a row, also has no entry. Nothing
  about the release rests on an `hmr` path: `hmr.reload_modules` reaches O-Remove only through
  `Loader.swap`, which instantiates through `Context.use` like everything else.

**What this does not change.** No paper semantics: the chain's *meaning* is identical at every
point, because every entry dropped has become `idΓ` before it is dropped. `Fiber.retire` is
untouched and still monotone; O-Retire is still the inverse Definition 52 says it is, and it is
still the only thing that takes a row out of service. §1.13's `Loader.revise` row keeps its
"accepted cost" wording only for an entry nothing removes.

### 11.2 Lines 6-8 are L-Begin, so `decide_refresh` is told whether the fiber is installed (blocker)

**The item.** A previous pass noted, without chasing it, that "`divert`'s load branch is
reachable from an ACTIVE fiber (`decide_refresh` sees no state), which would re-enter `reload`
without disposing the installed episode". It is reachable, through public calls only, and the
probe is in the close-out scratchpad (`probe_routes.py`, route 5):

1. a provider of `CACHE` installs its binding at a realm `shared` (`ctx.isolate(CACHE, shared).set(...)`,
   §9.8's blessed shape);
2. a dependent declaring `DB`, instantiated on `root.isolate(DB, shared)`, resolves its
   declaration **through that binding** — the store is realm-keyed and "two keys sharing a realm
   sharing one binding is Definition 24's whole mechanism" (paper line 1082), which is also why
   `decisions._provider` does not compare `impl.key` — and reaches ACTIVE at `{DB: cache}`;
3. the `CACHE` binding is withdrawn through its `ctx.set` handle. `notify` carries `CACHE`,
   Algorithm 3 Line 5's membership half (`key ∈ fiber.inject`) filters the dependent out, and it
   stays ACTIVE holding a target naming a provider the store no longer has;
4. a provider of `DB` installs at `shared`. *That* notification does reach the dependent, so its
   target moves from `{DB: cache}` to `{DB: source}` — two non-⊥ targets with ⊥ never recorded,
   `inertia is None`, no outcome — and Lines 6-8 fired on an installed fiber: `apply` ran a
   second time with the first episode's inverses still on `fiber.dispose` (observed:
   `apply`, `apply` with no inverse between them, `len(dispose.chain) == 2`, `dispose.epoch == 0`),
   `fiber.committed` was overwritten with the view the *old* episode's inverses would then run
   against, and a second `ω` was written with no L-Unload between the two.

That is Lemma 59(2) ("`ω_n` comes into existence only where `step = L-Begin(n)` and ceases only
where `step = L-Unload(n)`"), Lemma 59(4) and Theorem 70(3) ("a fiber reads the same bindings
for as long as it is loaded, its own teardown included") all violated at a state four public
calls reach. §2.5a already read Lines 6-8 as **L-Begin, "only from `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`"**; nothing
enforced it.

**The ruling (the session owner's stand-in).** `decide_refresh` takes a fifth argument,
`installed` (`θ ≠ 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, Lemma 59(4)), and the branch is
`if installed or target is NoTarget: return "unload"`. The premises are the rules' own:
`calculus.applicable` gives L-Begin `θ = Inactive` and gives L-Leave `θ = Active` with
`target ≠ recorded` and **no premise on the new target at all**, so an installed fiber whose
target moved leaves service first — whatever it moved to — and re-enters `reload` through Lines
32-34's chain. It is the same route `decide_reload_exit` already takes at a transition's exit,
"regardless of whether the new target is ⊥ or a different set of providers" (paper line 3221),
and it is §4.4's inter-transition chaining rather than a new mechanism: the dependent's old
episode is drained, reverted, reset and discarded, and only then does the next `ω` come into
existence. The printed Lines 6-11 branch on the target alone, which is sound exactly while no
reachable state holds an installed fiber whose target has moved to a different non-⊥ one; step
4 above is that state, so this is a deviation from the printed line in favour of the rule it
realizes, in the §2.0 shape (the decision is pure; the shell passes
`fiber.state is not FiberState.INACTIVE`).

**It is an input, not a guard, and it changes nothing else.** It is consulted *after*
`in_flight` and `failed`, so the inertial no-op and R-G's "a failed fiber records for ever" are
untouched; it does not touch the ⊥ case, so `"unload"` out of `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` stays exactly as
unreachable and as unguarded as §2.5 leaves it (maintained at `reload`'s early return, not
here); and Line 4's write stays unconditional. This **supersedes** §2.5's four-argument call and
§2.5a's L6-8 row, both of which now read `installed` as the premise L-Begin brings and `failed`
as the one §4.4 adds.

**`installed` and `in_flight` cannot disagree, and that is now a premise rather than only an
invariant, so it was checked at every write.** LOADING and UNLOADING are written in four places
(`divert`'s two branches, `reload`'s `"chain_unload"` and its terminal handler, `unload`'s
chain), each await-free and each pairing the tag with the `inertia` beside it, so no `divert`
can be reached between the two. `divert` creates the task **first** for §9.4's reason — a
`spawn_transition` from outside the loop's thread raises — and the three sites that write the
tag first all run inside a transition task, where `spawn` can only fail on a missing running
loop and so cannot. `reload`'s `"active"` case clears `inertia` *after* Line 19's notify, so a
refresh landing inside that notify sees ACTIVE **and** a handle: `in_flight` is read first and
answers `"record"`, exactly as before.

**What the probes found elsewhere, which is why nothing wider changed.** The other routes the
item asked about all reach the dependent as a ⊥ round trip, which is §2.5a's own account of a
replacement: a provider retired and replaced (equal value or not), a withdraw-and-reinstall in
one synchronous turn, and a notification landing during LOADING or UNLOADING all show
`release` before the next `apply`, one inverse on the chain and one epoch bump. The whole suite
run under a wrapper on `Runtime.divert` that reports any `"load"` decided for a non-INACTIVE
fiber (`detector_plugin.py`) reported **zero** findings across all 679 tests before the fix —
`patch_isolation` on a live entry and an HMR reload of a provider's module included, both of
which tear the old fiber down and await it (Algorithm 7's Line 9, §2.8) — so the shared-realm
sequence above is the only route found, and after the fix the probe reports none.

**Closed since by §12.5**, which notifies every reader of the realm; step 3 above can no longer
arise from a withdrawal or an install. What follows is the record as it stood.

**One thing this does not fix, recorded rather than closed.** Step 3 leaves an ACTIVE fiber
whose declared key is no longer provided, until some later notification *for a key it declares*
arrives. That is Algorithm 3 Line 5 exactly as printed, and `decisions.candidates` owns the
membership conjunct by the wave-2 ruling in §1.7; resolution follows the realm (Definition 24)
while notification follows the key, and the two part company only for a composition that puts
two keys at one realm. Making notification follow the realm as well is a change to Algorithm 3's
printed premise and a wider ruling than this pass should take alone: it belongs to the owner,
beside OD-8 and §4.4 Isolation. **Read the guarantee narrowly: the system does not notice that
state, and this pass does not make it notice.** `quiet` calls the fiber settled (ACTIVE with
`target == committed`) and `settle()` returns while `γ ⊭ d_n`; nothing recovers until a
notification for a key the fiber *declares* happens to arrive. What this pass guarantees is only
what happens when one does: L-Leave, the old episode's inverses, then the next L-Begin — never a
second episode installed on top of the first.

**Proof.** `..._lifecycle.py::test_a_swapped_provider_leaves_service_before_the_next_episode`
drives an installed fiber from one non-⊥ target to another against the real `Runtime` (since
§12.5 by rewriting its realm table, the withdrawal route of steps 3 and 4 being gone) and asserts the sequence, not the
endpoint: the tag record `[ACTIVE, UNLOADING, LOADING, ACTIVE]`, the reader's own events
`[apply, release:begin, release:end, apply]`, one inverse left on the chain and
`dispose.epoch == 1`. `..._decisions.py::test_decide_refresh_branch_table` pins the decision's
two new rows (an installed fiber at a changed non-⊥ target is `"unload"`; L-Begin is for an
uninstalled one) and `::test_failed_fiber_records_but_never_re_enters` pins that `failed` is
read first. Reverting the one-line branch fails both and nothing else; the remaining 678 tests
pass either way.

### 11.3 A spliced binding is withdrawn at the slot it moved to (blocker)

**The defect.** Algorithm 7 Lines 13-14 re-key one `Impl` from `s₁` to `s₂`, while
`Context.set`'s inverse withdrew the realm captured at install (OD-4(a)) and
`registry._provided_realms` went on reading the realm the issuing context resolves. For the one
provider shape that reaches the splice loop with work to do — one that pins the realm it installs
at, §9.8's blessed `ctx.isolate(k, s₁).set(k, v)`, so Line 9's reload reinstalls at `s₁` and not
at `ρ'` — those two part company **permanently** once the window closes, not only inside it. So
the provider reached INACTIVE with its accumulator run and empty while its binding stood in the
store (Corollary 69 false); O-Remove's `dom(σ_n) = ∅` premise could never hold again, so
`runtime.remove` and `Loader.revise` — §4.4 Configuration's composite, and failure's **only**
exit — refused that entry for ever; and the withdrawal's own `notify` went at `s₁`, so a
dependent holding the binding at `s₂` was never refreshed and stayed ACTIVE with `ω` naming a
retired, INACTIVE provider whose inverses had already run, with `Inspection.quiet()` reporting
the composition settled.

**The ruling.** The slot an install occupies is the authority for withdrawing it and for
notifying about it, and the install is identified by its own `Impl`. `coeffects.installed_at` is
that pure read; `Context.set`'s inverse withdraws at its answer and notifies with
`decisions.binding_test` at the realm it withdrew from. This is a **refinement of OD-4(a), not a
move to (b)**: it answers the captured realm whenever nothing moved the install, so the case
OD-4 was ruled on — `isolate` on the same lineage between the `set` and its disposal, which
moves no binding — is untouched and its pinning test unchanged. It is deliberately **not** a
`(provider, key)` search over the store: one fiber may legally install one key at two realms
through two derived contexts, which `(provider, key)` cannot tell apart.

**Declined.** `Loader._splice` rewriting the issuing context's own realm overlay (the first
candidate in the report) fixes neither half on its own — the inverse closes over a Python local
that no context rewrite reaches — and `Context.set` re-resolving at disposal is OD-4(b).

**The invariant it rests on**, checked rather than assumed: the only place in the package that
constructs an `Impl` for a slot of the live store is `Context.set`'s callback, and
`Loader._splice` *moves* the record (`built[splice.new] = built.pop(splice.old)`) rather than
rebuilding it, so identity survives the one operation that relocates a binding.
`coeffects.apply_operation` does replace a record — it is eq. 31's lift — but has no caller in
`src/` by design and its docstring now carries the obligation this puts on X-9.
`calculus.py`'s constructions are the simulator's own state model, not this store.
`testing.py`'s seam keeps `plan_unset` at the captured realm and needs no change: its `Store`
holds one fiber, no realm reassignment reaches it, and the provider guard is what its own
"cannot withdraw one binding twice" claim rests on.

**Left standing, with the measurement.** `_provided_realms` still reads the issuing context, so
Algorithm 5 Line 25's drain does **not** select a spliced binding's dependents; they are
deactivated by the withdrawal's own notify one step later instead of being drained ahead of the
provider's inverses. Unioning the slot into that reading restores the ordering and **hangs**
`test_splice_against_a_transition_in_flight`, which is exactly §10.1's recorded window argument
(Line 8 writes `ρ'` before Line 9's transition precisely so the old-realm dependents are not
drained on), so §10.1 stands. Nothing stated is falsified by the later deactivation: Theorem
70's third clause reads through `fiber.committed`, which holds the `Impl` by reference, and the
endpoint is the dependent INACTIVE with its inverse run and the store empty. Measured by what
the store held at the moment the dependent's own inverse ran, same shape both ways: not spliced,
`store=2` (the drain ran ahead of every withdrawal); spliced, `store=1` (the `CACHE` withdrawal
had already happened and is what refreshed it). Both end at `store=0` with the dependent
INACTIVE.

**One residual, not this finding and left for the owner.** An `isolate` edit that points **two**
keys of one entry at **one** realm still raises out of `release_realm` when it is driven through
`Loader.apply`: `Store` is keyed by realm alone, so Line 12's `not store[s₂]` skips the second
move, the old realm still holds that binding, and the `realms` arm releases the old names right
after `patch_isolation`. The entry is left half-reassigned but **not** wedged — it retires
cleanly, the store empties and O-Remove is accepted, which is what the fix above bought. Closing
it means deciding what such an edit *means*, since the two keys cannot both be served at one
realm, and that is a semantic question for the owner rather than a bug in the applier.

**Proof.** `..._loader.py::test_a_spliced_binding_is_withdrawn_at_the_slot_it_moved_to` and
`::test_a_dependent_of_a_spliced_binding_is_notified_when_it_goes` drive the teardown *after* the
reassignment, which is what `test_splice_moves_the_binding_and_skips_a_filled_destination` stops
short of and why this survived two passes; `..._coeffects.py`'s four `installed_at` tests pin the
pure read. Reverting either half of the fix on its own fails exactly the test that names it.
§2.7's "the splice is *always* a no-op" and `_provided_realms`' "the same realm everywhere except
inside Algorithm 7's window" were both false and are corrected in place.

### 11.4 `Loader.apply` records what the round did, not what it planned (blocker)

**The defect.** §1.13's `Loader.apply` row recorded the un-advanced applied tree and called its
consequence benign — "a mid-round raise leaves the applied-tree record un-advanced, so the next
round re-diffs from the previous tree". That re-diff was unrecoverable through `apply` in both
directions. **Create:** one round creates `a` and raises on `b`, so `a` is ACTIVE and in
`_records` while the record names neither; every later round diffs `a` as a creation and
`_instantiate` refuses it as a duplicate id, and `apply` of a tree naming nothing **returns**
having issued nothing, the diff being empty, leaving `a` ACTIVE with the configuration naming it
nowhere. That returning round is Theorem 80's endpoint falsified: the call completed and a
from-scratch load of the tree it named would hold no fiber. `boot` reaches it and raises without
returning a `Booted`, so the wedged loader and its live fiber are unreachable through boot's
return value. **Dispatch:** a `url` change whose `Resolver.load` raises leaves `revise` having
retracted and not re-instantiated, so the record is gone while the tree still names the entry,
and `_dispatch`'s no-record branch returned in silence for every later round whose `changes` did
not contain `enable`.

**The ruling.** Two halves. (1) `composition.applied_after` computes the record against reality,
at the **top** of every round as well as at the bottom — the per-field members are public and a
host calls them directly (`apply_config`'s fallback, HMR's entry swap, an operator's `enable`),
so a `revise` that raises drops a record with no round to re-record it, and taking the diff
against the last plan then dispatched nothing for that entry and left the repair to the round
after. Its rules: a planned entry counts as applied when the loader holds its
record or it is `disabled`, one with neither is dropped so the next round diffs the creation it
still is, and an entry the plan dropped but whose record is still held is kept at its old value
so a retraction that raised is retried. (2) `_dispatch`'s no-record branch calls `enable` for any
non-disabled recordless entry whatever the round's `changes` are. With half (1) in place the
shape the report found no longer reaches that arm, but a second one does and is what
`::test_a_rebuild_that_also_enables_brings_the_entry_up` drives: `reconcile_entry`
short-circuits a `url` change to `("rebuild",)` alone, so an edit that repoints a
**born-disabled** entry's url *and* clears its flag arrives with no `"enable"` in `changes` at
all and no record to dispatch against — the exact mirror of the `revise` case §1.13 already
records, and it was silently dropped. `enable` is total over both shapes. Each phase of `apply` is now gathered with
`return_exceptions=True` and the first failure re-raised afterwards, so the round has stopped
moving before the record is computed over it; a bare `gather` would have read a `revise` caught
between its retraction and its re-instantiation as an entry whose record was dropped.

**Still not transactional.** §5.2.1 claims only Theorem 80's endpoint and that is unchanged: a
round may still half-apply. What is fixed is that the *record* of what it applied is true, so the
endpoint is reachable from wherever a failed round left the composition.

**Proof.** `..._loader.py::test_a_survivor_of_a_half_done_create_round_is_reconcilable`,
`::test_an_entry_a_round_never_created_is_not_recorded_as_applied` (the sharp case: the round
that fixes the refusal names the entry *unchanged*, which only half 1 can bring up) and
`::test_an_entry_whose_revision_raised_comes_back_on_a_later_round`,
`::test_one_round_repairs_a_record_a_direct_revise_dropped` (the top-of-round half), plus two
unit tests on `applied_after` in `..._composition.py`. Reverting any one half fails exactly the
tests that name it.

### 11.5 A lost O-Insert is recorded on the fiber the premise refused (major)

**The defect.** §1.10a checks O-Insert's disjointness eagerly in `Context.use` so that the
conflict reaches the caller, but the insertion itself is in the armed callback, so for two
entries of **one** `Loader.apply` round both eager checks read a registry the winner has not
inserted into yet and the refusal happens in the loser's callback. `Context.effect`'s `on_raise`
charges that to the **arming** fiber, which for a top-level entry is the root marker — whose
`divert(⊥)` is a no-op at ⊥ and which `Inspection` does not project — so `apply`/`boot` returned
with no error, the loser was INACTIVE with `outcome=None` and no row, and the only copy of the
`ProvisionConflict` was somewhere nothing reads. The same collision across two rounds raises out
of `apply`, as §1.10a promises, so the eager check is defeated exactly on the concurrent create
path.

**The ruling.** `use`'s callback records the refusal on the fiber it refused — `outcome`, and
`origin = "iteration"` for the same reason `_failed` writes it, so `decide_refresh` answers
`"record"` for a fiber that holds no row — before raising. `loader.fiber_of(id).outcome` now
carries it.

**What this does not claim.** The round still returns successfully, `Inspection.quiet()` is still
`True` and `idle()` still reports no failure, because the loser holds no registry row and §4.4's
amendment to `quiet` reads rows. **Declined:** awaiting the issued insert inside `_create`/`_graft`
so that the round raises — paper line 3399 makes a reconciliation complete once its
instantiations and retirements have been *issued*, and awaiting them is a different contract.
Whether the root marker's `outcome` should reach `idle()` is left for the owner (§6). The
operator's repair route is also unchanged in itself — `loader.enable(entry)` raises the conflict
and, being `revise`, drops the record on the way out — but §11.4's top-of-round reconciliation is
what now makes the next `apply` bring that entry back instead of diffing it as unchanged for
ever.

**Proof.** `..._context.py::test_a_use_that_loses_a_concurrent_insert_records_it_on_its_own_fiber`
(the mechanism, beside `test_provision_disjointness_is_per_realm`'s sequential shape) and
`..._loader.py::test_a_round_that_loses_an_entry_to_a_collision_says_so_on_that_entry` (the
route). Both fail with the two-line write reverted.

### 11.6 `settle()` yields once before reading the count (minor)

**The defect.** With a zero transition count `while self._in_flight:` awaited nothing at all, so
the natural barrier poll — `while not Inspection(rt).quiet(): await rt.settle()`, which §1.10c
invites by making `settle()` the barrier every §4.3 property is stated at — spun without ever
letting the loop run the armed O-Insert task it was waiting for and wedged the event loop.

**The ruling.** One unconditional `await asyncio.sleep(0)` ahead of the count test. The count is
still the unit of quiescence; the yield only guarantees a caller polling on `settle()` makes
progress. `..._lifecycle.py::test_settle_yields_so_the_barrier_poll_converges` bounds the poll by
a turn count rather than a timeout, because the failure is a busy loop that awaits nothing a
timeout could fire against. The suite is unaffected either way at 694 tests.

### 11.7 Table 2's "with uid cleared" has no semantic content here (minor, documentation)

`registry.py`'s module docstring already ruled that dropping the row *is* O-Remove's "with uid
cleared": `Uid` is an `int` with no null value, the allocator is monotone so the name is never
issued again, and the `Fiber` object keeps its `uid` so a message about a removed fiber can name
it. Four places said "clears the uid" as though a field were written, and §4.1's O-Remove row
cited `test_remove_premises` for it while that test asserts the allocator's monotonicity. All
five are corrected to say "drops the row". No behaviour changes, so there is no regression test to
write; `test_remove_premises` already asserts what the row now cites.

### 11.8 A cancelled `Loader.apply` round is repairable by the next one (blocker)

**The defect.** §11.4 made the applied-tree record true of what a round *did* and claimed the
consequence that "the endpoint is reachable from wherever a failed round left the composition".
That held for a round that **raised** and not for one that was **cancelled**, which is the
ordinary host route: `async with asyncio.timeout(...): await loader.apply(tree)`. Two halves
were wrong, and the round-2 probes measured both with ordinary instantaneous components
(scratchpad `r2_rebuild_sweep.py`, `r2_timeout_apply.py`, `r2_timeout_reach.py`,
`r2_group_cancel.py`).

1. `composition.applied_after` reconciled per **entry id**, not per applied **value**. A planned
   entry counted as applied when the loader held its record — and for an *update* the id is held
   before and after, so a round interrupted between an entry's retraction and its
   re-instantiation recorded the **new** value as applied. Every later round then diffed the
   identical tree as unchanged and `apply` returned having issued nothing, with the entry and
   its dependents INACTIVE for good: Theorem 80's endpoint falsified by a round that succeeded,
   reached from the opposite side to §11.4's own `test_an_entry_a_round_never_created_is_not_
   recorded_as_applied`. The asymmetry was the tell: the same rule kept a *dropped* entry at its
   old value, so a cancelled **removal** was retried (control `r2_controls.py` C1) while a
   cancelled update was not. Every health signal called the composition settled — `outcome` None
   on every row, `quiet()` True, `settle()` returning, `idle()` re-raising nothing — and a new
   entry providing the same key was refused for ever by the stranded row's standing claim
   (Lemma 62(2)).
2. `Loader._reload_in_place` (Algorithm 7 Line 9, since divided by §11.26) began with `divert(⊥)` and ended with the
   `refresh` that brings the fiber back. A cancellation at either await in between left the
   fiber out of service with **nothing able to move it**: a provider declares no key, so no
   notification reaches it, and ⊥ was both its target and its recorded target, so every later
   `refresh` answered `"none"`. The next round could not repair it either — Line 8 writes `ρ'`
   *before* Line 9, so `Δ` is empty for the same edit and Line 9 is never re-driven.

**The ruling.** Two halves, each the smallest thing that makes the endpoint reachable again.

- **`applied_after` takes the record's value, not its id.** Its third argument is now
  `Mapping[str, Entry]` — `Loader._realized()`, each held id at the `_Record.entry` it was
  realized with. A planned entry the loader holds is recorded **at the record's value**, so an
  arm that never finished leaves the edit to be diffed again next round. The two values agree
  for every arm that completed, so a clean round is unchanged. This made the writes of
  `_Record.entry` load-bearing, and the three optimistic ones were moved behind the work they
  describe: `apply_config` writes it only where the `update` hook answered `True` (every other
  route realizes the payload through `revise`'s instantiation), `patch_isolation` after Line
  18's notify rather than at its top, and `disable` after the `await` that deactivates the
  fiber. `_instantiate`'s write was already at realization. **Two of those three are fixes and
  the third is uniformity**, said plainly because the distinction is testable: the `apply_config`
  one closes a defect that needs no cancellation at all (an `update` hook that *raises* left the
  payload recorded as applied, so the edit was dropped for ever), the `patch_isolation` one is
  the cancelled-reassignment half above, and the `disable` one changes nothing reachable —
  `fiber.retire()` is synchronous and has already happened, so the flag the old write recorded
  was true, and the re-diff a cancellation now causes is an idempotent second `await`.
- **Line 9's reload is issued in a `finally`** (by `patch_isolation` around `_leave`, and by a
  round's `_reconcile` for every entry it took out, §11.26). `refresh` is synchronous and the
  transition it spawns is owned by the runtime, not by the cancelled task, so the fiber comes
  back against the already-written `ρ'` whether this coroutine is resumed or not. It is
  `Runtime.reload`'s own `finally`-issued `refresh` (§2.5's early-return ruling) for that
  ruling's reason: a fiber must not be left at ⊥ with no rule able to move it. Where the
  cancellation lands during the unload the fiber is in flight, `decide_refresh` answers
  `"record"`, and §4.4's inter-transition chaining carries it back — the mechanism, not a new one.

**Still not transactional, and this says so.** §7.1(d) and §5.2.1 claim only Theorem 80's
endpoint, and a cancelled round is not rolled back. What is claimed is exactly §11.4's sentence,
now true of a cancellation too: the record of what the round applied is true, so the endpoint is
reachable through `apply`. Three things a cancellation still costs, measured rather than
reasoned:

- a `realms` round cancelled inside Line 9 does not run the splice, Line 18's notify, or the
  count-out of the old realm names. For an ordinary provider that is invisible at the endpoint —
  it reinstalls at `ρ'` and its own Line 19 notify reaches the dependents (measured at every
  cancellation turn, `r2_cancel_sweep.py`, unpinned arm: both fibers ACTIVE, the binding at the
  new realm). For a provider that **pins** its realm (`ctx.isolate(k, s₁).set(k, v)`, the one
  shape that reaches the splice loop with work to do) the binding stays at `s₁` and dependents
  at `s₂` stay INACTIVE, and a retry cannot repair it, `Δ` being empty. That is §11.3's residual
  reached by a cancellation, and closing it means resuming an interrupted reassignment — a new
  mechanism, and the owner's to ask for.
- the old shared realm names of such a round are not counted out, so `loader.realms` can list a
  realm no entry names until the loader is torn down. Bookkeeping only (§11.9 fixes the
  *refusal* path, not this one); teardown still balances the ledger and empties the store.
- a cancelled round's own `BaseException` is not rolled back anywhere, which is the sentence
  `hmr` states explicitly for Algorithm 10 (§1.14(3)) and which `Loader.apply`'s docstring now
  states for a reconciliation round.

**Proof.** Five tests, each pinning one named piece:

- `..._loader.py::test_a_cancelled_rebuild_round_is_retried_by_the_next_apply` — half 1 end to
  end: cancel the `revise` a `config` edit falls back to, at `_retract`'s gated `await fiber`,
  then apply the **identical** tree and assert the entry and its consumer come back ACTIVE at
  the new payload;
- `::test_a_cancelled_reassignment_still_issues_its_reload` — half 2: cancel Line 9's unload and
  assert the entry comes back at the new realm with **no** second round at all;
- `::test_a_config_hook_that_raised_is_retried_by_the_next_round` and
  `::test_a_cancelled_reassignment_does_not_record_the_isolate_it_never_applied` — the two
  load-bearing `_Record.entry` writes, read through `Loader.entry_of`, which is the public
  reading of that field;
- `..._composition.py::test_applied_after_keeps_an_entry_whose_arm_never_moved_it` — the pure
  rule on its own.

Every loop is bounded by a turn count rather than a timeout (§11.6's reason). Reverting half 1
fails the first and the unit test; reverting half 2 fails the second; reverting either write move
fails exactly the test that names it; the rest of the suite passes either way. Two test
components were added for this: `toy:slow_release_db`, a provider whose **inverse** waits at a
gate (`slow_consume_db` holds a *load* at one, and every composite here is interrupted during an
unload), and `toy:touchy`, whose `update` hook raises once and applies after that.

### 11.9 One refused realm release abandons neither the rest nor itself (minor)

**The defect.** `Loader._release_realms` decremented and released name by name, and
`release_realm` raises on a slot the store still holds. A cross-entry reassignment reaches that
(two entries pinning one key at shared realms of their own, one edited onto the other's realm —
§11.3's residual in its cross-entry shape), and the raise left the rest of the loop unrun: the
names after the refusing one in an unordered `frozenset` were never counted out, while the
record already carried the new names, so no later retraction could count them out either. The
refused name itself sat in `_shared` at a count of zero with nothing that would try again
(`release_realm` restores the atom deliberately, so that a binding is never stranded at a realm
nothing can name). Measured 3/3 runs: `loader.realms` listed `alpha` and `a-db` after both
entries were gone and after `apply(empty)` — `Loader.realms`'s own docstring is "a realm is
discarded once no entry names it".

**The ruling.** The count is bookkeeping and cannot fail; discarding the atom is what the store
can refuse. So they are separated: `_release_realms` counts **every** name out first, and
`_discard_unnamed` then attempts one release per zero-count name in the whole table and re-raises
the first refusal afterwards. Two consequences, both intended: a release the store refused is
**retried** the next time the loader counts anything out (the occupant is another entry's, so the
slot empties when that entry goes), and a realm minted for an instantiation that then raised —
`_realms_for_entry` runs before `Context.use` — is discarded for the same reason. The refusal
still reaches the caller, because it is the one signal that a reassignment left a binding where
the configuration no longer puts it.

**Proof.** `..._loader.py::test_a_refused_release_leaves_no_realm_no_entry_names` drives the
cross-entry collision through `apply`, asserts the refusal still reaches the caller, and asserts
`dict(loader.realms) == {}` once both entries are gone. Reverting the split fails it on two
retained names and nothing else changes.

### 11.10 A provider may withdraw its own binding mid-episode, and Line 25 then drains on nobody (superseded by §11.15)

**Superseded.** The window this section records is closed: the theorem wins over the printed
line. What follows is why it was once kept open.

**The state.** `ctx.set` and `ctx.effect` return a `Dispose` handle, and `Context.effect`'s OD-7
refusal covers an UNLOADING or INACTIVE fiber only, so an **ACTIVE** fiber may apply one
constituent of its own accumulator `g_n`. Lemma 59(3) puts `Ψ^t = g_n` only where
`step^t = L-Unload(n)`, and Lemma 67(1)'s proof says a fiber at ACTIVE "is acted on only by
L-Leave, O-Retire, and the blocked L-Unload, of which the first two have `Ψ^t = id_Γ`" — so that
call is a step the calculus has no rule for. In the window it opens, Algorithm 5 Line 25 reads
both its key set (`decisions.provided`) and its realm test
(`decisions.binding_test(Runtime._provided_realms(...))`) off the **live store**, which no longer
holds what the provider installed, so the drain selects nobody and Lines 26-34 run immediately.
Four printed results are false at once: Lemma 67(1), Theorem 70(2), Theorem 70(3) and L-Unload's
own premise `¬relied_n`. The harm is the one the guard exists for — the provider's non-coeffect
resources are released while a dependent is still handing them back (paper line 1853: "closing a
connection pool typically means handing the connections back to whatever provided them").
Reproduced through the public API with one `Dispose` call and one `retire()`
(scratchpad `probe_r2_b.py`), and with **no** O-Retire on the provider at all — a middle that
withdraws its own key and then leaves service by L-Leave when its own provider goes
(`probe_r2_c.py`).

**The ruling: the port keeps the printed line and records the deviation.** Three reasons, in the
order they decide it.

1. **Algorithm 5 as printed has the same gap** — its `provided(fiber)` is empty in that window
   whichever of OD-15's two readings is taken, since Line 25's realm half is built from the same
   store pass. §5.1.1 and paper line 3279 ("a component that wants its replacement to propagate
   withdraws the binding and installs it afresh") sanction the very operation that opens it. This
   is therefore not a transcription slip to repair but a question about the paper's own model,
   and "paper fidelity is the default".
2. **Refusing the operation (close it at the handle) withdraws line 3279's idiom** from every
   provider that has a dependent. A `relied`-keyed sibling of OD-7's state test, raised in
   `engine.arm`'s `dispose` or in `Context.set`'s inverse, is faithful to Lemma 59(3) — and it
   makes the sanctioned replacement route raise on exactly the compositions that have a reason
   to use it.
3. **Widening the drain works, and is still the owner's to take.** Giving Line 25 the dependents
   `relied` would name — for each key a *committed view* attributes to this fiber, that
   dependent's own realm — restores the ordering. It was implemented and measured rather than
   reasoned about, in the **narrow** form that is the only safe one: the fallback applies only to
   keys the store no longer holds from this fiber, so a provision that still stands is read off
   the store exactly as now. Result: **the whole suite passes** — including
   `test_splice_against_a_transition_in_flight`, by construction rather than by luck, the
   binding still standing when Algorithm 7's Line 9 runs so no fallback is reached there — and the
   window closes (the characterization test below is the only failure, which is what it is for).
   The patch is kept at `.../closeout/registry.option_b.py` in the close-out scratchpad.

   Two costs this design previously ascribed to that widening are **not** its own, and are
   corrected here so the option is not rejected for the wrong reason. `decisions.candidates`
   iterates the registry unfiltered by lifecycle state and `unload` excludes only the fiber
   itself (§10.2), so today's store-reading drain **already** awaits LOADING and UNLOADING
   dependents — `test_provider_table_frozen_while_relied_upon` depends on exactly that. And a
   mutual-reliance cycle is already reachable through the store reading alone (A declares `k1`
   and provides `k2`, B the reverse, both ACTIVE across episodes through a third provider:
   Line 5's `key ∈ inject` plus the realm match selects each in the other's drain, with no
   committed view consulted), so a drain cycle is not a class the widening introduces.

   What is left is the reason it is not taken here: it is a change to a printed premise, in the
   one reading §10.1 and §11.3 have each already ruled *not* to widen, and the paper has no step
   for the operation that opens the window — so "the rule the printed line realizes" is the
   undecided question rather than the answer. §11.2's deviation is not the precedent: there the
   printed line produced a state the paper's own lemmas forbid, which is a repair.

   **One shape is unmeasured**, and the green suite should not be read as covering it: no test
   drives an in-episode withdrawal with a dependent **LOADING and gated inside its own `apply`**.
   The ordering test below has an ACTIVE dependent blocked in its *inverse*. That is where
   (b)-narrow's await is longest, and it is the case to write first if the option is accepted.

**What is lost and what is not.** Nothing hangs and nothing is left installed: in both probes the
chain ends with every fiber INACTIVE, the store empty and `quiet()` true, and Theorem 70(3)'s
*read* half still works (the dependent's `ctx[DB]` resolves through the committed `Impl`, R-C).
The ordering alone is lost. §4.1's three matrix rows that asserted the bracketing are narrowed to
the route their tests actually drive — a provider whose binding is in the store when it leaves
service — and OD-15's cell is corrected: its "the two differ only for such a component" and "no
theorem in the paper distinguishes them" were both false, Theorem 70(2) being the theorem and
line 3279's idiom the ordinary provider.

**Proof.** `..._ordering.py::test_a_provider_that_withdrew_in_episode_drains_on_nobody` pins the
window as the deviation it is: at the turn the provider reaches INACTIVE the dependent is
UNLOADING and the provider's own inverse has already run, and at the endpoint the log shows the
lost bracketing with the store empty. It is a characterization test, not a regression test —
there is no fix to revert — and its docstring says so, so that whoever closes the window knows
which test to rewrite.

### 11.11 `Inspection.quiet`'s docstring claimed §11.2 could not happen (minor, documentation)

The docstring said the recorded and the recomputed target "answer the same for every state a
caller can observe … wherever no transition is in flight the recorded target *is* the recomputed
one". §11.2's declined divergence is exactly a counterexample, and the round-2 probe
(`r2_never_activates.py`) reaches it from the other side: a dependent declaring `DB` is
instantiated on `root.isolate(DB, shared)`; a provider then installs `CACHE` at that same realm
with `ctx.isolate(CACHE, shared).set(...)`. Resolution follows the realm (Definition 24) so the
slot satisfies the declaration, while notification follows the key (Algorithm 3 Line 5) so the
dependent is filtered out — INACTIVE at a recorded ⊥ with `outcome` None, no transition in
flight, `quiet()` True, and one `runtime.refresh(dependent)` bringing it ACTIVE at
`target={DB: 3}` reading `the-cache`. Same divergence as §11.2's residual, with the fiber
starting INACTIVE rather than degrading from a working state.

**Superseded by §12.5**, which makes notification follow the realm. As it stood:

The behaviour is §11.2's standing ruling and is **not** re-opened here: making notification
follow the realm changes Algorithm 3's printed premise and is the owner's, beside OD-8. What is
corrected is the claim in shipped source. The docstring now says the two readings part company
exactly where §11.2 bites, cites it, and repeats its narrow reading — the system does not notice
that state and `quiet` does not either — so a reader who finds the state finds the ruling instead
of an assurance that it cannot happen. No behaviour changes, so there is no regression test to
write; `calculus.quiet` remains the reading that recomputes and therefore the one that disagrees.

### 11.12 A creator's next episode takes O-Remove for its last one's children (blocker)

**The defect.** `ctx.use`'s inverse is O-Retire (Definition 52) and nothing took O-Remove for a
row a component had instantiated: `Loader` and `hmr` remove the rows of their own entries, and
no rule fires for the rest. O-Insert's `∀m. p ∩ p_m = ∅` ranges over every row, a retired one
included (Lemma 62(2)), so a component that used a *providing* child failed with
`ProvisionConflict` against its own dead child the first time a dependency was replaced, and,
being failed, was never retried. Its retired rows also piled up, one per episode.

**The ruling.** `Runtime.reload` takes O-Remove, ahead of Line 13's reading and Line 14's block,
for the retired rows whose `π` is this fiber, children before parent. One that claims a key,
itself or beneath it, is waited for, since its binding stands until its own unload ends; one
that claims nothing is taken only if it is already INACTIVE. A target that moves during the wait
is caught by the early return the method already has. With nothing to reclaim the step suspends
on nothing, so no other schedule changes.

**Why there and not in the inverse.** Removing inside `use`'s inverse makes the creator's
*unload* wait on the child's and drops the row the moment the creator leaves, which changes what
O-Retire means for every caller (and what `Inspection` can still show of a composition that
failed). L-Begin is the one point where the retired row is in the way. The cost: a fiber that is
retired and not coming back keeps its retired children in `F_γ`, for whoever orchestrates it to
remove, children first; and a creator whose providing child never finishes its setup now waits
where it used to fail.

### 11.13 `await fiber` gives an armed O-Insert its turn (minor)

`ctx.use` arms O-Insert as a task and returns the fiber, so `await ctx.use(c)` found no
transition and returned at once with `c` not yet a row. `Fiber._wait_until_settled` now yields
once when the fiber is INACTIVE, un-retired, has no transition and is not a row, which is
§11.6's ruling for `settle()`. A row is read at once, so Line 25's drain is scheduled as before.


### 11.14 A retraction awaits a subtree from the top and removes it from the bottom

**The defect.** `Loader._drop_subtree` walked the rows beneath an entry children first,
awaiting and removing as it went. A grandchild is retired by its parent's inverses, so at the
moment the walk read it (before the parent had unloaded) it was still ACTIVE, `await` returned
at once, it was passed over, and `Runtime.remove` then refused its parent. `Loader.revise` of
any entry whose child used a child raised whenever the child was slow to leave.

**The ruling.** Await every row of the subtree parents first, then remove children first.

### 11.15 The guard on L-Unload waits on committed views (blocker)

**The defect.** Line 25 as printed waits for the fibers its notify selects, from
`provided(fiber)` and a realm test. L-Unload's premise is `¬relied_n` (Definition 54), read off
committed views. The two part in four places, and in each the provider's inverses ran while a
dependent still named it (Theorem 70(2)): a binding the provider withdrew through its own `set`
handle (§11.10); one Algorithm 7 spliced, whose issuing context resolves the old realm; a realm
Algorithm 7 rewrote before Line 9's unload; and a dependent whose reload ended in a
`CancelledError`, which ended the `gather` while its chained unload was still running.

**The ruling: the departure from Algorithm 5 Line 25 is taken.** `Runtime.unload` notifies as
printed and then then waits until `decisions.relied` answers false, which is the same
predicate `calculus` applies to L-Unload. Each relying row is refreshed, and its transitions are
waited for one at a time with `asyncio.wait`. A relying row with nothing in flight is not waited
for (Theorem 73(2)). A dependent's cancellation is no longer re-raised by the provider's unload.

**What it costs.** `Loader.patch_isolation` and a revision now wait where they used to complete:
a dependent whose load never returns holds its provider, and the reassignment, until it is
cancelled or lands.

### 11.16 `ctx.effect` runs its callback at the call (blocker)

**The defect.** The inverse took its place in the chain when `ctx.effect` was called, and the
callback ran a loop turn later, so whatever the component did inline next was applied first and
reverted last (Theorem 16).

**The ruling.** `Context.effect` arms with `eager=True`: the task starts inside the call and
runs to its first suspension, which is footnote 2's eager host. `ctx.set` has installed when it
returns. What an async callback does after its first `await` runs beside the caller, where only
independence orders it (Theorem 43); no chain position can make that LIFO.

`arm` pushes `dispose` **before** it spawns, against Line 17's place after Line 11, so an effect
the callback arms on the same accumulator reverts before the one that armed it: what the outer
callback opened first is still there while the inner one is reverted.

`Context.use` keeps the lazy start: its inverse is O-Retire, which writes only the child's own
`τ` and commutes with every other inverse on the parent's chain. A host whose `spawn` ignores
`eager` loses Theorem 16; `Context.set`'s re-check of the slot is what remains for such a host.

### 11.17 `shutdown` never cancels a teardown (blocker)

**The defect.** Past its grace `shutdown` cancelled every task that was not a disposal task,
unload transitions among them. A cancelled drain fell through to Line 26 with a dependent still
tearing down, and a cancelled `lifo` started a dependent's older inverses while a newer one was
still running.

**The ruling.** Only the transitions of LOADING fibers are cancelled, and each chains into its
own unload. A teardown that hangs leaves its fiber and every provider waiting on it UNLOADING
when `shutdown` returns. The root marker's inverses run in a transition of their own that is
waited for and not cancelled.

### 11.18 An iteration's raise is recorded over a recovery's (blocker)

**The defect.** `reload` wrote a raise only into an empty `outcome`. After any inverse had failed,
a later load's raise left `origin` at `"recovery"`, so `unload` chained back into `reload` at an
unchanged target, without end.

**The ruling.** The raise is recorded whenever no iteration's raise stands. It replaces a recovery
failure: §4.4 has one outcome per fiber, and the one that withholds re-entry is this one.

### 11.19 A component's own `CancelledError` is its raise (blocker)

**The defect.** OD-6 read every `CancelledError` as the host's, so a component that cancelled a
task of its own and awaited it, or awaited a future somebody else cancelled, wrote no outcome
and was loaded again at once, without end. In an armed effect it left the fiber ACTIVE with a
half-installed effect and nothing recorded.

**The ruling.** `engine.attempt` returns a `CancelledError` the task was not asked for
(`Task.cancelling()` did not grow) as a `StrayCancellation`, and §4.4's Failure route takes it.
`execute` itself is unchanged and re-raises every one. An armed step's is **not** a failure when
the effect is disarmed or its fiber is leaving: a newer inverse that cancels the task the step
waits on is the teardown, and failing the fiber for it would withhold re-entry after an ordinary
dependency change.

### 11.20 A load whose effect raised does not land ACTIVE (blocker)

**The defect.** An armed effect raising while its fiber was LOADING diverted it to ⊥ under
`"record"`. A later notification recorded the live target again, the reload exit saw nothing
raised and an unmoved target, and the fiber went ACTIVE carrying an iteration's failure, which
`decide_refresh` then records for ever: no rule could deactivate it.

**The ruling.** The failure is a premise of both of `reload`'s checks, not the target alone: the
guard stops at the next step boundary and the exit takes `chain_unload`.

### 11.21 A step in flight may still register while its fiber leaves (blocker)

**The defect.** An armed effect's step outlives the fiber's L-Leave (Algorithm 1 Lines 13-16
wait for it). Its `ctx.set`, `ctx.effect` or `ctx.use` met OD-7's refusal, which was recorded as
the step's raise: an ordinary dependency change failed a healthy fiber for good.

**The ruling.** Such a registration is part of the step, so it goes onto an accumulator of the
effect's own (`engine.landing`), reverted by that effect's recovery ahead of what the step
yielded. OD-7's refusal stands for a registration from anywhere else, and from a step already
waited for or abandoned. A `ctx.use` there may be reverted before its O-Insert, and then
takes none.

**Departure from the paper.** Algorithm 1 as printed prepends such a registration onto
`ctx.dispose`, which Algorithm 5 may already be applying, so nothing would revert it (Theorem 16,
Corollary 69).

### 11.22 An inverse's own `CancelledError` is a failure (blocker)

**The defect.** `lifo` cannot tell an inverse's `t.cancel(); await t` from the host cancelling
the teardown, so it re-raised it with every other failure as `__cause__`, which `unload` and
`asyncio.shield` both drop. The fiber settled INACTIVE with no outcome.

**The ruling.** `effects.unwind` asks the task, as §11.19 does, and raises a `RecoveryFailed` of
the stray cancellation and the other failures, a `"recovery"` outcome. The idiom itself is
reported too, since nothing after its `await` ran; `await asyncio.wait((task,))` is the way to
write it. `lifo` is unchanged.

### 11.23 `ι(k)` is merged at the read, not at the derivation (blocker)

**The defect.** The loader writes an entry's `intercept` onto its frame as written, and a lookup
took the first overlay holding the key, so a child entry that intercepted a key dropped its
group's interception of it. `Context.intercept` merged at derivation instead, which froze the
ancestor's `ι(k)` into the child: a later in-place update never reached it.

**The ruling.** Every overlay holds only its own `ν`. `_intercepts_for` folds them with `⊕_k`
from the root down at each read, the nearer taking priority. This is Definition 27's
`ι[k ↦ ι(k) ⊕_k ν]` where nothing changes, and line 3415's "consulted at read time" where
something does. It replaces the first-hit rule §1.4 states, for `ι` alone: `ρ` and the delimiter
tags still take the nearest overlay.

### 11.24 `σ(k)` is the installed key's, not the reader's (blocker)

**The defect.** `Key` equality is by name, and `view` and `metadata` were read off the `Key` the
reader passed, so a `Key` of its own with that name read the value unviewed, with no `d(k)` or
`ι(k)` applied.

**The ruling.** The `view` is the `Impl`'s key's, and so is `⊕_k` where the reader's key has the
same name. Where two keys are isolated to one realm and the names differ, the slot's `view` is
still the provider's, and `d`, `ι` and `⊕` are those of the key asked for (Definition 27 indexes
`ι` by `K`, not `R`).

### 11.25 `UndeclaredAccess` names the accessor

**The defect.** Line 6 is reached at the root, and the error named the root marker's uid, which
is no component's.

**The ruling.** It names the accessing fiber. `InactiveAccess` still names the frame that
declares the key (Line 5).

### 11.26 A round ends where a load of its tree would (blocker)

**The defects** (paper review, bugs 15-22). Two `apply` calls at once diffed against one record
and left fibers no tree names. Only removed entries were retracted before the creations, so a
`url` rebuild, a disabled entry or a group's child kept its claim against its own replacement,
for ever in the disabled case. A move between groups was refused as a duplicate id and could lose
the entry. `config` with `disabled` in one edit raised; an edit of a disabled child raised. The
first arm of a round recorded the whole entry, so a later arm that raised was never retried.
Algorithm 7 moved a provision onto a claimed `(key, realm)` pair unchecked.

**The rulings.**

- **One round at a time.** A lock is held by `apply`, `patch_isolation`, `apply_config`, `revise`
  and `enable`. `disable` takes none: `retire` is monotone, and a host restarting several rows
  must be able to retire them together. A component must not await one of the locked members
  from its own setup or teardown.
- **Every release, then every claim**, in four steps with an await between each:
  1. **Retract every entry that releases a claim by going**: removed, moved to another group (or
     to or from none), disabled, repointed, a group's child reassigned, a new `config` for a
     component with no `update` hook (under it the component may no longer instantiate a row it
     did), for a group's child also one it has no episode to take (§13.1), and the reassignments
     below that take the composite. A group's `update` hook cannot
     await, so it cannot do this itself. `include`'s rows are its file's and are not touched.
  2. **Take every entry reassigned in place out of service**: all write `ρ'` and `divert(⊥)`
     before any of them suspends, and the round waits for all of them to unload.
  3. **Apply the other changes** to entries the loader still holds: `metadata`, and `config`
     through the hook. A child a group gains here is checked against every `ρ'` and finds the
     slot empty.
  4. **Bring the reassigned entries back, and instantiate**: the creations, and every entry
     step 1 retracted and the tree still names. Steps 2 and 4 are in a `try`, whose `finally`
     refreshes every entry step 2 took out (§11.8).
- **`apply` drops the row of a disabled entry.** `Loader.disable` is unchanged (O-Retire alone);
  the next round whose tree disables the entry takes the O-Remove.
- **Each member records only the field it realized**, and a hook that raises has its cell put
  back.
- **A reassignment is checked against O-Insert's premise**, all of a round's at their new realms
  at once, so an exchange is allowed. `patch_isolation` raises `ProvisionConflict` having
  written nothing. In `apply` the refused entry takes §4.4's composite and is refused by `use`,
  as a load of the new tree would refuse it.

**Departures from the paper.** Algorithm 7 reassigns one entry: it drives the transition and goes
straight on to the splice, and line 3410 runs the loader's changes concurrently. Run that way, one
entry installs at a realm another has not yet withdrawn from and fails with `AlreadyProvided` for
good, which a load of the same tree never does (Theorem 80). So a round divides Line 9: the unload
half of every reassignment, then the other releases, then the reload halves. And Lines 10-14 read
`d₂` off the provider before the transition, so by the splice the old slot may hold another mover's
binding: only one the entry's own fiber, or one beneath it, installed is moved (`own`, eq. 64, read
of the binding that is moved).

Algorithm 7 as printed has no disjointness premise either, so it reaches
registries no load of the configuration can (Theorem 80; O-Insert, line 1663). It is also not
used where the composite is needed for the same endpoint: with a new `config` (in place, one
episode would pair the old payload with the new realm), on a failed entry (the same fiber is
never tried again), and on a `group` or `include` (the children's claims move only when they are
instantiated again).

**Still open.** `patch_isolation` called directly on a group checks the group's own claims only,
and Lines 10-14 move a binding whose provider pins another realm than the one it is moved to. A
component with an `update` hook that declines is revised in step 3, so two of them in one round,
one dropping the row whose claim the other's new row takes, still run at once.

### 11.27 A `use` refused at its re-check is released (blocker)

**The defect** (bug 23). The refused fiber is never a row, so O-Remove never dropped its entry on
the parent's accumulator, and at the root the marker's `outcome` held the conflict, which names
both fibers.

**The ruling.** The `use` callback discards the entry wherever it takes no O-Insert, and the root
marker drops a `ProvisionConflict` that names a claimant: that fiber carries it already.

### 11.28 A key is indexed for as long as a fiber declares it (blocker)

**The defect** (bug 24). The loader's name-to-`Key` index only grew. A module imported again makes
its `Key`s again, so reloading one that declared a key, or one whose stale tree held the module
that did, was refused as a second object of the name, on every attempt.

**The ruling.** A name stays in the index, and another object takes it once no fiber in service
declares it: none of the registry's rows or the loader's records that is not retired. A batch of
`swap` leaves the fibers it is replacing, and theirs, out of that count, or the first one swapped
would be refused against the second. A live fiber outside the batch still refuses the new object,
which rolls the reload back: the two would resolve to two store slots under one name. A host that
holds the old object itself must read it from the module again.

### 11.29 Algorithm 10's swap is the loader's (blocker)

**The defect** (bug 25). The rollback rebuilt the entry whose import failed with `Loader.enable`,
which instantiates on the loader's own context. A group's child then no longer retired with its
group, and the group could not load again while the child held its id.

**The ruling.** Lines 3-12 are `Loader.swap`, which holds each entry's context across the
retraction and instantiates there both ways. It holds the loader's lock for the batch.

**Departure from the paper.** Lines 4 and 9 iterate every stale entry. `swap` passes over one
with no fiber in service (there is nothing to dispose, and the `ctx.use` would bring up a fiber
that was switched off) and one beneath another of the batch (its parent loads it again).

### 11.30 A package's binding over its submodule is the package's (blocker)

**The defect** (bug 26). `from pk.thing import thing` leaves a function at `pk.thing`. Line 2
deleted it as if it were the submodule, and Line 8 put the submodule there, so a rolled-back
reload left the package broken. Where the package is not reloaded, importing the submodule again
binds the module over the name as well.

**The ruling.** Line 2 deletes a parent's attribute only where it is the submodule, and records
whatever is there; Line 8 writes that back. A submodule shadowed this way, under a package that is
not evicted, is imported before the swap and the package's binding put back. The package was not
executed again, so it keeps the object it imported before.

**Departure from the paper.** That import is a step Algorithm 10 does not have. A failure in it
restores the caches with nothing swapped.

## 12. The port against the paper

A review of the port against the paper listed the places where the two part. This section covers
those in effects, disposal, the runtime, access, keys, the oracle (`calculus`, `trace`) and the
brokers: what was closed, and what is kept, with the reason. The tests for 12.1 to 12.7 are
`tests/test_cordis_divergences.py`; for 12.9 to 12.11 `tests/test_cordis_calculus.py` and
`tests/test_cordis_trace.py`; for 12.12 the suites of `cordis-helpers` and of the plugins it
names.

### 12.1 A teardown disarms every armed effect at once

Line 3296 halts every iteration of a fiber before any inverse runs. `unwind` alone reached each
effect only when the LIFO chain did, so an older iterator kept applying while a newer inverse was
slow. `Accumulator.disarm` counts teardowns, an armed effect's guard reads the count, and `unload`
and `shutdown` call it before they unwind.

An effect's own `dispose` disarms it when that coroutine first runs, not at the call (12.8).

### 12.2 A raise from a disarmed step belongs to the disposal

Algorithm 1 Line 15 awaits the task, so a step that fails under a disposal fails that disposal.
The port also reported it to the fiber, which recorded an iteration failure against a fiber whose
effect had already been switched off, and withheld its re-entry for good. Now only an armed
effect's raise reaches the fiber. Otherwise `dispose` raises it after the inverses have run, and
under a teardown that is a failed recovery: recorded, reported by `idle()`, and no bar to
re-entry (line 2909 withholds only an iteration's raise).

### 12.3 No iteration once the provider has left, and no ACTIVE on a replaced binding

Lines 17-23 compare target views, which name providers. Two cases get past that. A provider in
UNLOADING is still named by a dependent that has not been refreshed yet, and one that withdraws a
binding and installs another while the dependent is LOADING keeps the same view. **Departure:**
a load stops at its next iteration boundary once any provider it committed is out of ACTIVE, and
at its exit unloads when a committed install is no longer in the store (`stale`).

### 12.4 An install keeps its identity through a lifted operation

eq. 31's lift replaces the value in a slot, and the port does that with a new `Impl`. `set`'s
inverse looked for the old object, found none, and left the binding in the store for ever.
`Impl.install` is a token the copy carries, and `installed_at` matches on it.

### 12.5 A notification follows the realm, as resolution does

Algorithm 3 Line 5 refreshes a fiber for a key it declares, while its declaration resolves by
realm (Definition 24). With two keys at one realm, a withdrawal under one left a dependent of the
other ACTIVE against an empty slot, and an install left it INACTIVE. **Departure:** `notify` also
refreshes every row that declares any key resolving to a changed realm (`decisions.readers`). This
closes the residual §11.2 and §11.11 recorded.

A `NotifyTest` of the caller's own selects alone, Algorithm 7's `affected` among them; a provider
it reassigns reloads, and Lines 19 and 25 then reach the readers. `Runtime.rewrite_context` still
notifies nobody.

### 12.6 `set` keeps to the claims O-Insert recorded

O-Insert admits one claimant per `(k, r)` and reads the realm of the row's own context. A `set`
through a derived context could install at a pair another row claimed, which then failed on
providing. It is now `ProvisionConflict` at the `set`. A row that also declares the key is not
counted: it loads only after another fiber has bound the pair, so it never installs there.

### 12.7 An inherited read survives a move of the ancestor

The realm test on Algorithm 6's frames (§2.6) compared the ancestor's realm now with the reader's.
A revision that moved the ancestor alone made a descendant's undeclared read raise
`UndeclaredAccess` in its own teardown. An ancestor also answers when its committed binding sits
at the realm the reader resolves, which by Definition 24 is what the key means to the reader.

### 12.8 Kept as they are, in the runtime and keys

**The dispose grace can lose an inverse** (§9.2). A step still running after `DISPOSE_GRACE` (1 s)
is cancelled, and what it had not yet yielded is lost. For a one-step coroutine effect that is its
whole inverse, against Line 15. An unbounded wait would break Theorem 73(2). Open for the owner: a
`grace=` argument to `ctx.effect` would let a component with a slow acquisition say so.

**Separately built `Key` objects of one name are different keys** (§1.2). Each has its own realm,
so disjointness does not see them and a consumer of one is never linked to a provider of the
other. One `Key` object per name, shared, is the author's obligation; the Loader refuses a second
object. Open for the owner: make a name its own realm, or refuse the second object at O-Insert.

**A shared realm label is one realm for every key that uses it.** The loader keys shared realms by
label, so `isolate: {db: x, cache: x}` puts both keys in one slot. Lines 3425-3431 can be read
either way, and line 1082 allows two keys to share a realm, while §4.4 reads the store's keys as
`(k, r)` pairs. What it costs: O-Insert admits `(db, x)` and `(cache, x)` as two pairs, then the
second provider fails with `AlreadyProvided`, and with one provider alone a consumer of the other
key reads its value. Open for the owner: key shared realms by `(key, label)`.

**A raise in a `ctx.effect` on an ACTIVE fiber fails the fiber.** No rule of Table 1 has this
transition. It is kept: the alternative is a fiber that stays ACTIVE with part of its effects
missing.

**A LOADING fiber may have no committed view yet.** `reload` writes it after waiting for the last
episode's claims, so such a fiber that is diverted goes to INACTIVE with nothing to revert. The
wait comes before any effect, so it is L-Begin not yet taken.

**`cordis_helpers` `dismiss(grace=)` cancels inside a setup step**, as `shutdown` cancels a load
past its grace. Inverses already yielded run; what the cancelled step did and had not yet yielded
is lost.

**`dispose` disarms when its coroutine first runs**, where Lines 12-14 disarm at the call, so an
iterator can take another step before a disposal that was only scheduled. Closing it means a
synchronous half for `dispose` and one more name in the gate's purity budget. Open for the owner.

### 12.9 The oracle's operations can commute

eq. 31 computes the new value from the value bound at the time, and the inverse applies `g` to the
value bound when it runs. The oracle's one operation stage wrote a constant and undid it with
another, so no two operations commuted, and unloading one of two consumers of a commutative key
withdrew the other's contribution too (Theorem 68). A `Stage` may now carry an `Invertible`:
`value` is then the argument, and the inverse is the same token with the two maps exchanged.

**Narrower than eq. 30, on purpose:** `backward` reads the argument and not the value the
operation met. A `Stage` stays a comparable value from which `edit^t` recovers `h` (Definition
58), and the operations Definition 46 can witness (an entry under its own name, a count) need no
more. An operation whose inverse depends on what it displaced is the constant write, `restore`,
which stays, and which commutes with no other write. The shell still performs no operation (X-9).

### 12.10 A refused instantiation is the iteration's own raise

The paper gives no rule for an instantiation whose O-Insert premises fail. In the oracle the
iteration does not yield, so L-Iter and L-Finish lack a premise, and at `target = ω` so does
L-Divert: the state was not quiet and `enabled` was empty, against Theorem 73(1). The shell's
`Context.use` raises there, so `enabled` now offers `L-Divert-Fail` for that fiber, and for no
other: elsewhere whether an iteration raises is not for a schedule to choose.

A forward "retire" or "restrict" stage writes nothing. Definition 56 has neither form, and run
forward a "retire" wrote another fiber's `τ` (Lemma 59(5)).

### 12.11 `transpose` holds Lemma 78(1) to its independence hypothesis

It left independence unchecked, citing Lemma 66, which assumes every key witnessed. The port's
keys are `commutative=False` unless declared, so it swapped two writes at one key and answered
with a different state. Two programs that both operate at a key are now refused unless the key is
`commutative` and every operation there has an `op`. The witness itself is still taken as given.
A key only one fiber operates at needs no check: its provider takes no activation step while a
consumer can.

### 12.12 A broker does not tell which contributor came first

Definition 44 needs two registrations to read the same in either order. `Registry` iterated in
registration order, and two readers of `Hooks` (`/compact`'s `carried` lines, `/release`'s
answer) passed it on. `Registry` now reads by name and both readers sort.

Kept:

- **Two registrations of one name do not commute.** The second is refused, whichever it is. The
  paper's table draws its own identifier (lines 1470-1476); a tool's or a command's name is what
  the model or the person calls it by, so it is chosen, and unique names are a precondition, like
  O-Insert's one provider per key. Open for the owner: an extension's tool named like a built-in
  one (`agent`, `memory`) that registers before the built-in row is up takes the name, and the
  built-in row fails. Only `python` is reserved.
- **`Hooks` iterates in the order added.** Callables have no order to read them by, so
  order-freedom is each reader's, unchecked, as Definition 46's witness is.

## 13. The loader, modules and HMR against the paper

The rest of the review of §12: what was closed, and what is kept or waits for the owner. The
tests are in `test_cordis_loader.py`, `test_cordis_modules.py` and `test_cordis_hmr.py`.

### 13.1 A group's child is updated where it stands

Lines 3419-3422 create, remove or update each child of a group by the same per-field dispatch as
any entry. The port rebuilt the whole group for a removal or for any change but `intercept`, which
restarted the siblings. `apply`'s first phase (§11.26) now retracts every child that is removed,
disabled, repointed or reassigned, and one given a `config` with no episode or hook to take it, so
`group`'s synchronous hook has only to instantiate, and to hand `intercept` and `config` to the
children it keeps. A child that cannot be instantiated there rebuilds the group, which fails
with it as a load of the new list does; raised from the hook, the group kept the old list and a
revert restored nothing.

**Departures.** A child's `isolate` change takes §4.4's composite, not Algorithm 7, which awaits.
A child whose hook declines its new `config` still rebuilds the group, and so does a removal or a
reassignment handed to `apply_config` directly.

### 13.2 A declined module stays loaded

Algorithm 9 stops at `declined` (Line 4), so Algorithm 10 evicts no declined module, and line
3492 makes the externals among them modules that cannot be hot-replaced. The port's eviction over
dotted prefixes took every submodule of an accepted package, those included. `modules.evicts` now
lets the nearest prefix either set holds decide, and declined wins. A changed external is in both
sets: `ReloadPlan.restart` names it, and the restart is the watcher's owner's.

Python binds a submodule on its package only when it first loads it, so a module kept under an
evicted package is set on the package's new object, which is imported for that before the swap
(a step Algorithm 10 does not have). A package body that writes `import pkg.kept` and then reads
`pkg.kept` while it runs finds no attribute, and the reload rolls back.

**Departure.** A submodule that neither set holds still goes with its package.

### 13.3 Kept, or open for the owner

**An inverse that imports at run time reverts against the new module.** Line 2 evicts before
Line 5 disposes, as printed. An inverse that closes over what its effect touched, which is what an
inverse is (Definition 8), is unaffected; one that says `import registry` in its body gets the
re-executed module, removes nothing from it, and the reload reports success. The obligation is the
author's: close over it. Disposing every stale fiber before evicting would lift it, at the price
of no replacement starting until all of them are instantiated.

**`cordis:hmr` installs nothing.** Composing it gives no hot replacement: the three phases are
called by whoever owns a watcher (§1.14), nothing in this repository is one, and both shipped
resolvers (`cordis-helpers`) answer no imports. Open for the owner: build the engine (a watcher, a
`Resolver.imports` that reports real edges, and a channel from the component to its `Loader`), or
remove the component until there is one.

**Nothing is written back to an entry.** Lines 3361-3364 have a component that disables itself
or revises its configuration change its entry. A fiber that retires itself leaves the entry
saying it is enabled: applying the same tree does nothing, and a boot from it starts it again. No
component can revise its own configuration at all. The loader does not own the persisted
configuration, so writing back needs a channel to the host that does. Open for the owner, when a
host persists a tree.

**`patch_isolation` called directly does not retry a failed entry.** It reloads the same fiber,
whose outcome stands. `apply` takes the composite for one (§11.26).
