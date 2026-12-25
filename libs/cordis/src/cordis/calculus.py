"""The rules as a pure, per-step relation (DESIGN.md §1.8, paper §4.2 and §4.3).

An executable model of the calculus over an immutable state: **ten rules** — the nine of §4.2
plus §4.4 Failure's `L-Divert-Fail`, held outside the `NINE` constant — and the §4.3
predicates. It is the oracle the invariants suite checks the shell against, and it reuses
`decisions`' predicates rather than restating them, so the two cannot disagree about *decision*
content — only about how the state is threaded, which is what the conformance test checks.

It is a **per-step** relation: what is stated over whole histories lives one layer up, in
`trace` (§1.8b).

Four readings this module fixes, each one a place the design or the paper leaves a choice and
each one load-bearing for the suites above it:

- **One shared realm.** §4.1 reads "every key at one shared realm" (paper line 1677), so every
  realm table the calculus hands `decisions` is empty and `coeffects.realm_of` falls through to
  `key.own_realm`. That is what makes `plan_insert`'s `(k, r)`-pair premise degenerate to
  Definition 63 clause (2)'s key-set disjointness, and what lets a realm-keyed `Store` be read
  as a key-keyed one throughout.
- **`σ_γ` and `σ_γ^K` are different projections, and the equivalences read the second.**
  `sigma` is eq. 46, the union over ACTIVE fibers; `sigma_at` is eq. 47, the union over *every*
  fiber. Definition 51 says outright that eq. 47 "is the coeffect projection Definition 33 is
  read at throughout this section", and paper lines 1713-1714 give the reason: "a write to a
  lifecycle state can move a table into or out of `σ_γ` with every binding left as it stands,
  whereas `σ_γ^S` moves only where some binding does". So `store_equiv` reads `σ^K`; reading
  `σ_γ` there would make L-Leave — a rule that writes one control field and no binding — move
  `≃_K`, and Lemma 59's and Theorem 68's accounting with it.
- **The stage grammar is data, not a closure** (`Stage`, below). Definition 56's three iteration
  forms are what `Ψ^t = pr₁ ∘ i` has to perform, and Lemma 57's confinement is a claim about
  them; opaque tokens leave `state_map` nothing to do and the oracle vacuous. A token this
  module cannot interpret is the unit iteration: it writes nothing and yields no inverse.
- **A stage carries its own inverse's payload.** `edit^t` "assign[s] to the fields it names the
  values the premises computed at `γ^t`" (paper line 2022) while being applied to `Ψ^t(γ^t)`,
  so `h` — the inverse the iteration yielded — has to be recoverable from the token alone.
  `Stage.restore`, `Stage.op` and `Stage.uid` are what make that true, and what make
  `apply_step == edit ∘ state_map` an identity rather than an approximation. So an operation
  here is one of two kinds: a constant write, undone by the value its author names, or an
  `Invertible`, whose inverse reads the argument alone.

- **§4.4 Failure is taken whole.** `L-Divert-Fail` is the tenth rule *and* L-Begin requires an
  error-free fiber (paper lines 2909-2910), because the amendment that makes `quiet` admit a
  failed fiber (line 2911) and the one that withholds its re-entry are one sentence of the
  paper. Taking the first alone leaves a quiescent state offering a step no host would take.
- **An instantiation carries its O-Insert's premises**, so an inadmissible one is an iteration
  that does not yield and no forward rule applies (`_yields`). Without that the model wrote a
  second claim on a provided key and so broke Theorem 64 at an applicable step.

One consequence for whoever reads a `Step` next: §1.8 calls `Step.error` "a plain symbolic
token so a step stays comparable and hashable", and `Step.insert` reaches a `Spec.apply` whose
stage payloads a test may legitimately fill with an unhashable value. Steps stay `==`-comparable
throughout and are **not** reliably hashable, so `trace` keys an episode on a trace index and
never puts a `Step` in a set.

Everything here is pure: no entry in `[tool.pypeeker.no-impure-functions].exclude` names this
module, and none is wanted.
"""

from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from cordis.coeffects import realm_of
from cordis.component import Component
from cordis.decisions import Claim, Quiescence, Reliance, digest, plan_insert, relied, resolve, target_view
from cordis.decisions import quiet as _rows_are_quiet
from cordis.effects import Accumulator, Callback, Dispose
from cordis.keys import Key, KeyEq, NoTarget, Realm, Uid
from cordis.model import (
    ContextLike,
    FiberLike,
    FiberState,
    HostLike,
    Impl,
    Origin,
    Realms,
    Store,
    Target,
    View,
)

__all__ = [
    "NINE",
    "EqLookup",
    "Invertible",
    "Root",
    "Row",
    "Rule",
    "Spec",
    "Stage",
    "StageKind",
    "State",
    "Step",
    "acyclic",
    "active_set",
    "apply_step",
    "applicable",
    "edit",
    "enabled",
    "precedence",
    "projection_equiv",
    "quiet",
    "rename",
    "sigma",
    "sigma_at",
    "state_equiv",
    "state_map",
    "store_equiv",
    "store_equiv_at",
    "support",
    "vestigial",
    "well_formed",
]

Rule = Literal[
    "O-Insert",
    "O-Retire",
    "O-Remove",
    "L-Begin",
    "L-Iter",
    "L-Finish",
    "L-Divert",
    "L-Leave",
    "L-Unload",
    "L-Divert-Fail",
]
"""The nine rules of §4.2 **plus** §4.4 Failure's route as a tenth member held outside `NINE`.

Paper line 2905 makes a raise "exit `Reloading` by the route of an aborting L-Divert whose
premise on the target view is dropped, the iteration rather than the environment choosing the
abort" — the same rule with one premise dropped and an outcome written, so it is a `Rule` and
not a side route. That is what lets `replay`, `transpose` and `delete_episode` skip a failing
fiber's steps exactly as they skip any other."""

NINE: tuple[Rule, ...] = (
    "O-Insert",
    "O-Retire",
    "O-Remove",
    "L-Begin",
    "L-Iter",
    "L-Finish",
    "L-Divert",
    "L-Leave",
    "L-Unload",
)
"""The nine proper, which Lemma 59, Theorem 64 and `trace.table1` are stated over."""

_LIFECYCLE: tuple[Rule, ...] = ("L-Begin", "L-Iter", "L-Finish", "L-Divert", "L-Leave", "L-Unload")
"""The six rules `enabled` searches — Theorem 73's own list (paper lines 2539-2541).

`L-Divert-Fail` is deliberately absent: whether an iteration raises is the iteration's business
and not the environment's, so a failure is never a step a scheduler may *choose*, and `enabled`
adds it only where the iteration has no other outcome (`_refused`). Progress is
read over these six, and while the theorem "appeals to the aborting alternative of L-Divert
nowhere" (paper line 2541) that alternative is still a rule, so both of L-Divert's are
searched."""

_REFUSAL = sentinel("_REFUSAL")
"""The `ξ` of an instantiation whose O-Insert the premises refuse, as `enabled` offers it."""

Root = sentinel("Root")
"""The `root` marker of Definition 49, tested with `is` (R-D's discipline)."""

type EqLookup = Callable[[Key[Any, Any]], KeyEq[Any]]
"""A per-key `≃_k`, supplied by the caller.

Every §4.3 property is stated up to `≃_K` and paper lines 2416-2419 reject `==` outright, so
comparing with `==` would be testing a strictly stronger and sometimes false claim.

**This module ships no default lookup, deliberately** (§1.8, settled at the wave-5 integration).
The conventional one is `key.eq or (==)`, four lines a caller writes for itself — and a caller
that reads a result at `≃_K` characteristically wants the `==` lookup *as well*, as a
first-class argument, to assert that the weaker reading is the one the paper claims and the
stronger one is false. A shared default would be reached for where that contrast is the
subject, and would quietly turn it into a formality."""

_ONE_REALM: Realms = frozendict()
"""§4.1's one shared realm: the empty `ρ`, at which `realm_of` is `key.own_realm` for every key.

"We read every key at one shared realm instead" (paper line 1677). Every realm table this
module hands `decisions` is this one, so the realm discipline of §3.2.3 is present in the
*types* the oracle shares with the shell and absent from its content, which is what §4.1 says
of the calculus."""

StageKind = Literal["provide", "operate", "restrict", "instantiate", "retire"]
"""Definition 56's three iteration forms, plus the two forms the inverses they yield take.

Forward (Definition 56, paper lines 1957-1961): a `"provide"` stage at a key of `p_n`, an
`"operate"` stage at a key of `d_n ∪ p_n`, and an `"instantiate"` (Definition 52).

Inverse (Definition 55's proof, paper lines 1970-1971: "the inverse it yields, the lift of the
operation's inverse or the restriction at `k ∈ p_n`, writes the same binding or removes it from
`σ_n`"): an operation's inverse is another `"operate"` writing the value it displaced, a
provision's is the `"restrict"` that removes the binding from `σ_n`, and an instantiation's is
the `"retire"` of Definition 52 — "the inverse retires rather than removes" (paper line 1779).
The two inverse forms never appear in a `Row.apply`; they are what an accumulator is made of."""


@dataclass(frozen=True, slots=True)
class Spec:
    """`(d, p, e) ∈ ℭΓ` (Definition 48) as the data an insertion carries.

    O-Insert's conclusion writes `⟨d, p, e, π, ∅, ⊥, 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾⟩`, so a `Step` naming only a uid
    cannot express it and `apply_step` could not be the total function of `(step, γ)` alone that
    Definition 58 requires. This is that missing half: `Step.insert` for an orchestrator's
    O-Insert and `Stage.spec` for Definition 52's, which fixes `π = n` itself.

    It carries no `π` (the rule supplies it: `Step.parent`, or the acting fiber for an
    instantiation) and no lifecycle field at all, so no caller can hand O-Insert a row that is
    already ACTIVE or already holds a table — the three the rule fixes are fixed here by
    absence.
    """

    inject: frozendict[Key[Any, Any], Any] = field(default_factory=frozendict)
    provide: frozenset[Key[Any, Any]] = frozenset()
    apply: tuple[object, ...] = ()


@dataclass(frozen=True, slots=True)
class Invertible:
    """An operation `a ∈ 𝒜_k` as the oracle holds one: eq. 30 with an inverse that reads the
    argument and nothing of the state the operation was applied at.

    `forward(v, x)` is the value the operation leaves and `backward(v', x)` withdraws it from
    whatever value holds by then, the author owing `backward(forward(v, x), x) ≃_k v`
    (Definition 8). That is what lets `h` be recovered from the token alone, and what an
    operation needs to commute with another at its key: an entry added under its own name, a
    count moved by an amount. An operation whose inverse depends on what it displaced is the
    constant write a `Stage` without an `op` makes, which commutes with no other write.
    """

    forward: Callable[[Any, Any], Any]
    backward: Callable[[Any, Any], Any]


@dataclass(frozen=True, slots=True)
class Stage:
    """One iteration of `e_n`, as a value (Definition 56; `StageKind` has the grammar).

    A symbolic step: hashable, comparable and replayable, which is what lets a history be a
    value. `key`/`value` are a provision's or an operation's binding, `spec` an instantiation's
    component and `uid` **the name it draws**. An operation is one of two kinds: without an
    `op` it writes `value` and its inverse writes `restore` back, and with one `value` is the
    argument `x` of eq. 30 and `restore` is unread.

    The name is on the token rather than drawn by the rule because Definition 58's `edit^t` is
    applied to `Ψ^t(γ^t)` while computing its values at `γ^t`: an instantiation's inverse is
    "the O-Retire of the fiber so instantiated" (Definition 52), so the name has to be
    recoverable from the step and the state alone. A *recorded* history is exactly what Lemma 61
    reads up to a renaming of the names its instantiations drew, so recording it is faithful;
    `restore` is the same decision at an operation's inverse.
    """

    kind: StageKind
    key: Key[Any, Any] | None = None
    value: Any = None
    restore: Any = None
    spec: Spec | None = None
    uid: Uid | None = None
    op: Invertible | None = None


@dataclass(frozen=True, slots=True)
class Row:
    """`⟨d, p, e, π, σ, τ, θ⟩` (Definition 49), plus §4.4's outcome.

    `remaining`/`accumulator` carry `θ`'s `i` and `g` as tuples of symbolic steps so a history
    is replayable and comparable. `outcome` is §4.4's error, carried as a field beside `state`,
    never as a state tag (R-G); it carries **no `origin`**, because the calculus models an
    iteration's raise (`L-Divert-Fail`) and nothing else — a `RecoveryFailed` is a host concern
    with no rule behind it.

    `apply`, `remaining` and `accumulator` are typed against `object` as the design states them:
    a `Stage` is what this module interprets and anything else is the unit iteration (it writes
    nothing and yields no inverse), so a `Row` built by a unit that knows nothing of the grammar
    still threads through every rule. An `apply` that is not a tuple is read as the empty
    program, which is the unit iterator `ℑΓ` contains.
    """

    inject: frozendict[Key[Any, Any], Any]
    provide: frozenset[Key[Any, Any]]
    apply: object
    parent: Uid | Root
    table: Store
    retired: bool
    state: FiberState
    remaining: tuple[object, ...]
    accumulator: tuple[object, ...]
    committed: View | None
    outcome: object | None = None


@dataclass(frozen=True, slots=True)
class State:
    """`γ`, with `F_γ` (Definition 50, eq. 45)."""

    fibers: frozendict[Uid, Row]
    next_uid: Uid


@dataclass(frozen=True, slots=True)
class Step:
    """`step^t = r(n)` (Definition 58, eq. 51).

    `landing` picks L-Divert's alternative (the second premise's disjunction, paper line 1870);
    `error` is the `Ξ` value an `L-Divert-Fail` step carries, as a plain symbolic token so a
    step stays comparable and hashable.

    `insert` and `parent` are O-Insert's conclusion: `⟨d, p, e, π, …⟩` is not a function of
    `(γ, n)`, so without them `apply_step` could not write it and `applicable` could not read
    the premises `(d, p, e) ∈ ℭΓ`, `π ∈ dom(F_γ) ∪ {root}` and `∀m. p ∩ p_m = ∅`. A step with
    `insert=None` is simply not an applicable O-Insert, which keeps both functions total.
    """

    rule: Rule
    uid: Uid
    landing: bool = True
    error: object | None = None
    insert: Spec | None = None
    parent: Uid | Root = Root


class _Void:
    """The `ContextLike` an `Impl` the calculus installed names.

    `Impl` holds the context the `set` was issued on (R-C), and the calculus has no contexts: it
    models the rules, where a binding is a value in a table. Every member raises, so a reader of
    a calculus binding that reaches for a context learns so at the call rather than through a
    silently empty answer.
    """

    __slots__ = ()

    @property
    def fiber(self) -> FiberLike:
        """Unreachable: a calculus binding names no context."""
        raise NotImplementedError(
            "a calculus binding carries no context, so it names no fiber through one: read "
            "impl.fiber, which is the name the rule installed the binding under."
        )

    @property
    def host(self) -> HostLike:
        """Unreachable: a calculus binding names no runtime."""
        raise NotImplementedError(
            "a calculus binding carries no runtime: the calculus models the rules as values, "
            "and a Runtime is the shell's. Drive a real Runtime to reach a host."
        )

    def __getitem__[V](self, key: Key[V, Any], /) -> V:
        """Unreachable: Algorithm 6 is the shell's, not the calculus's."""
        raise NotImplementedError(
            "a calculus binding carries no context to resolve an access through: Algorithm 6 is "
            "the shell's. Read the store the step produced with sigma(state) or sigma_at(state, keys)."
        )

    def effect(self, callback: Callback, /, *, label: str | None = None) -> Dispose:
        """Unreachable: the calculus performs no effect, it models the rule that does."""
        named = f" ({label})" if label is not None else ""
        raise NotImplementedError(
            f"a calculus binding carries no context to arm an effect{named} on: the calculus "
            f"performs nothing, it models the rule that does. Write the effect as a Stage in "
            f"Row.apply and let apply_step run it."
        )

    def tag(self, key: Key[Any, Any], /) -> object:
        """Unreachable: delimiters are §5.2.1's, outside the calculus."""
        raise NotImplementedError(
            "a calculus binding carries no delimiters: a tag is §5.2.1's isolation, which §4.1 "
            "does not model — every key here sits at the one shared realm."
        )

    def realms(self, keys: AbstractSet[Key[Any, Any]], /) -> Realms:
        """Unreachable: §4.1 reads every key at one shared realm, so `ρ` is not modelled."""
        raise NotImplementedError("the calculus has one shared realm and no realm table")

    def derive_for(self, fiber: FiberLike, /) -> ContextLike:
        """Unreachable: Algorithm 4 Line 8 is the shell's."""
        raise NotImplementedError(
            "a calculus binding carries no context to derive a child from: Algorithm 4 Line 8 is "
            "the shell's. An O-Insert here is a Stage of kind 'instantiate', which writes a Row."
        )


_VOID: ContextLike = _Void()
"""The one `_Void`, shared by every binding the calculus installs."""


def _nothing() -> None:
    """A `Callback` that installs nothing — the `e` a `_Name` does not carry."""
    return


class _Name:
    """The provider identity an `Impl` the calculus installed carries.

    One record per binding holds its provider as a `FiberLike` (R-C), and everything read off
    that provider here is `impl.fiber.uid` — Definition 50's atom, "compared only by equality".
    A reference model has no `Fiber`, so this is the one object it mints to carry a name:
    Definition 49's remaining fields sit at their fresh values and nothing reads them.

    Equality is by `uid` alone, so two bindings installed by one name compare equal wherever
    `Impl`'s own `__eq__` is consulted, and `rename` rebuilds a binding's provider by minting
    the image of its name.
    """

    uid: Uid
    inject: frozendict[Key[Any, Any], Any]
    provide: frozenset[Key[Any, Any]]
    name: str
    apply: Callback
    state: FiberState
    outcome: BaseException | None
    origin: Origin
    retired: bool
    committed: View | None
    target: Target | NoTarget
    inertia: Any
    dispose: Accumulator
    enrolment: Dispose | None

    def __init__(self, uid: Uid, /) -> None:
        self.uid = uid
        self.inject = frozendict()
        self.provide = frozenset()
        self.name = f"n{uid}"
        self.apply = _nothing
        self.state = FiberState.INACTIVE
        self.outcome = None
        self.origin = "none"
        self.retired = False
        self.committed = None
        self.target = NoTarget
        self.inertia = None
        self.dispose = Accumulator()
        # A calculus name is not instantiated by a `ctx.use`, so nothing armed an entry for it
        # (§11): the retirement of a name here is O-Retire written out as a rule, not a closure.
        self.enrolment = None

    def __repr__(self) -> str:
        return f"<name {self.uid}>"

    def __eq__(self, other: object, /) -> bool:
        return isinstance(other, _Name) and other.uid == self.uid

    def __hash__(self) -> int:
        return hash(("_Name", self.uid))

    @property
    def ctx(self) -> ContextLike:
        """The void context: a calculus binding names no context."""
        return _VOID

    @property
    def parent(self) -> ContextLike:
        """The void context: `π` is a uid in `Row.parent`, not a context here."""
        return _VOID


def _as_fiber(uid: Uid, /) -> FiberLike:
    """A name as the `FiberLike` an `Impl` asks for."""
    return _Name(uid)


def _program(apply: object, /) -> tuple[object, ...]:
    """`e_n` as the iterator L-Begin installs: a tuple of iterations, or the unit."""
    return apply if isinstance(apply, tuple) else ()


def _stage(token: object, /) -> Stage | None:
    """One iteration, where this module can interpret it; `None` is the unit iteration."""
    return token if isinstance(token, Stage) else None


def _replace_row(state: State, uid: Uid, row: Row, /) -> State:
    """`γ[n ↦ ⟨⋯⟩]` (Definition 50)."""
    return State(fibers=frozendict({**state.fibers, uid: row}), next_uid=state.next_uid)


def _holder(state: State, key: Key[Any, Any], /) -> Uid | None:
    """The one fiber whose own table holds the binding at `key`, or `None`.

    One by Definition 63 clause (2): provisions are disjoint, so a key lies "in the table of
    exactly one" fiber (paper line 1664). The lookup runs over every fiber and not the ACTIVE
    ones alone, because an operation stage acts on the table that holds the binding "over every
    fiber and not the 𝖠𝖼𝗍𝗂𝗏𝖾 ones alone as Definition 51 reads the tables" (paper lines
    1954-1956).
    """
    realm = realm_of(_ONE_REALM, key)
    for uid, row in state.fibers.items():
        impl = row.table.get(realm)
        if impl is not None and impl.key == key:
            return uid
    return None


def _without(table: Store, realm: Realm, /) -> Store:
    """`σ ∖ r` — a table with one realm's binding gone."""
    return frozendict({held: impl for held, impl in table.items() if held != realm})


def _insertable(state: State, stage: Stage, /) -> bool:
    """Whether Definition 52's instantiation can take its O-Insert at `state`.

    "In place of a state map it takes the O-Insert of that component with `π = n`. The rule
    draws the name, **subject to the freshness premise of O-Insert**" (paper lines 1774-1777),
    and Table 1's note (lines 2051-2053) has an instantiating `Ψ^t` carry "the writes of the
    O-Insert row at the name it draws" — so it carries that row's premises too. Both are read
    through the same `decisions.plan_insert` that `applicable("O-Insert")` reads, so the oracle
    cannot disagree with itself about the one premise two rules share.

    The provision premise is the half an earlier draft of this module dropped, and dropping it
    falsified the claim the module exists to check: an instantiation of a component providing a
    key a live fiber already provides wrote a second claim on it, which is Definition 63 clause
    (2) broken by an *applicable* step and so Theorem 64 false.
    """
    return (
        stage.spec is not None
        and stage.uid is not None
        and stage.uid not in state.fibers
        and plan_insert(stage.spec.provide, _ONE_REALM, _claims(state)) is None
    )


def _yields(state: State, token: object, /) -> bool:
    """Whether the iteration `i(γ)` yields a triple at all — L-Iter's and L-Finish's third premise.

    Every form of Definition 56's grammar yields one, save an instantiation whose O-Insert
    cannot be taken (`_insertable`): the primitive *is* that O-Insert, so where the premises
    refuse it there is no `(δ, h, −)` for a premise to match, and no forward rule applies. The
    shell agrees by construction — `Context.use` consults the same `plan_insert` and **raises**
    where it refuses — so the calculus's answer for such an iteration is `L-Divert-Fail`, which
    stays applicable, and not a forward step.

    This is the one place the grammar is policed, and it is policed because the alternative is
    silent: an inadmissible instantiation writes nothing while still yielding the O-Retire of
    Definition 52 as its inverse, so a later L-Unload would write the `τ` of a fiber this one
    never instantiated — a write Lemma 59(5) attributes to an O-Retire of that fiber alone. A
    provision outside `p_n` or an operation outside `d_n ∪ p_n` needs no premise here: its
    inverse is confined to the binding it did not write, so writing nothing is the whole of it.
    """
    stage = _stage(token)
    return stage is None or stage.kind != "instantiate" or _insertable(state, stage)


def _landing(state: State, row: Row, /) -> bool:
    """Whether the iteration this row is holding yields, the empty program counting as the unit.

    A `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀` row with nothing remaining is holding the unit iterator, which yields
    `(γ, idΓ, 𝖭𝗈𝗍𝗁𝗂𝗇𝗀)` (Definition 17) and so lands.
    """
    return not row.remaining or _yields(state, row.remaining[0])


def _iteration(state: State, uid: Uid, token: object, /) -> State:
    """`pr₁ ∘ i` of one forward iteration, in Definition 56's three forms alone.

    "restrict" and "retire" are what inverses are made of and no forward iteration (paper lines
    1957-1961), so a program holding one writes nothing there, as `_inverse` yields nothing for
    it: run forward, a "retire" wrote another fiber's `τ`, which Lemma 59(5) gives to an
    O-Retire alone.
    """
    stage = _stage(token)
    if stage is None or stage.kind in ("restrict", "retire"):
        return state
    return _perform(state, uid, stage)


def _perform(state: State, uid: Uid, stage: Stage, /) -> State:
    """One map of `𝔐(e_n)`, a forward iteration's or an inverse's, confined to `n` (Definition
    55, Lemma 57).

    A stage outside Definition 56's grammar at `n` — a provision outside `p_n`, an operation
    outside `d_n ∪ p_n`, an instantiation whose O-Insert the premises refuse — writes nothing:
    the program is then not a member of `ℑ_𝒜(n)`, which Definition 56 *requires* of every
    fiber's effect function, and the calculus models no such program. Writing anyway would
    break Definition 63's clause (1) or (2) and so Theorem 64, which is the claim this module
    exists to check.
    """
    row = state.fibers.get(uid)
    if row is None:
        return state
    match stage.kind:
        case "provide":
            if stage.key is None or stage.key not in row.provide:
                return state
            impl = Impl(stage.key, stage.value, _as_fiber(uid), _VOID)
            table = frozendict({**row.table, realm_of(_ONE_REALM, stage.key): impl})
            return _replace_row(state, uid, replace(row, table=table))
        case "operate":
            if stage.key is None or not (stage.key in row.inject or stage.key in row.provide):
                return state
            holder = _holder(state, stage.key)
            if holder is None:
                return state
            held = state.fibers[holder]
            realm = realm_of(_ONE_REALM, stage.key)
            impl = held.table[realm]
            written = stage.value if stage.op is None else stage.op.forward(impl.value, stage.value)
            moved = replace(impl, value=written)
            return _replace_row(state, holder, replace(held, table=frozendict({**held.table, realm: moved})))
        case "restrict":
            if stage.key is None:
                return state
            realm = realm_of(_ONE_REALM, stage.key)
            installed = row.table.get(realm)
            if installed is None or installed.fiber.uid != uid:
                return state
            return _replace_row(state, uid, replace(row, table=_without(row.table, realm)))
        case "instantiate":
            if stage.spec is None or stage.uid is None or not _insertable(state, stage):
                return state
            child = Row(
                inject=stage.spec.inject,
                provide=stage.spec.provide,
                apply=stage.spec.apply,
                parent=uid,
                table=frozendict(),
                retired=False,
                state=FiberState.INACTIVE,
                remaining=(),
                accumulator=(),
                committed=None,
            )
            return State(
                fibers=frozendict({**state.fibers, stage.uid: child}),
                next_uid=max(state.next_uid, stage.uid + 1),
            )
        case "retire":
            if stage.uid is None or stage.uid not in state.fibers:
                return state
            return _replace_row(state, stage.uid, replace(state.fibers[stage.uid], retired=True))


def _inverse(token: object, /) -> Stage | None:
    """`h`, the inverse the iteration yields (Definition 55's proof, paper lines 1970-1971).

    A provision's inverse is the restriction that removes its binding from `σ_n`; an operation's
    is the operation writing back the value it displaced; an instantiation's is the O-Retire of
    the fiber it instantiated (Definition 52), which "retires rather than removes". The unit
    iteration, and both inverse forms themselves, yield `idΓ` — `None`, which `_fold` drops.
    """
    stage = _stage(token)
    if stage is None:
        return None
    match stage.kind:
        case "provide":
            return Stage("restrict", key=stage.key)
        case "operate" if stage.op is not None:
            return replace(stage, op=Invertible(forward=stage.op.backward, backward=stage.op.forward))
        case "operate":
            return Stage("operate", key=stage.key, value=stage.restore, restore=stage.value)
        case "instantiate":
            return Stage("retire", uid=stage.uid)
        case _:
            return None


def _fold(accumulator: tuple[object, ...], new: Stage | None, /) -> tuple[object, ...]:
    """`g ∘ h` (Definition 18, **R-A**): a prepend, so position 0 is the newest and runs first.

    The same convention as `effects.fold`, which is what lets a shell trace and a calculus trace
    be compared accumulator for accumulator.
    """
    return accumulator if new is None else (new, *accumulator)


def _apply_accumulator(state: State, uid: Uid, /) -> State:
    """`g(γ)` — L-Unload's `Ψ^t`, newest inverse first (paper line 1849).

    The only rule in the calculus that applies an accumulator; an L-Divert routes into
    `𝖴𝗇𝗅𝗈𝖺𝖽𝗂𝗇𝗀` rather than applying one of its own.
    """
    row = state.fibers.get(uid)
    if row is None:
        return state
    for token in row.accumulator:
        stage = _stage(token)
        if stage is not None:
            state = _perform(state, uid, stage)
    return state


def active_set(state: State, /) -> frozenset[Uid]:
    """`{n : θ_n = Active}`."""
    return frozenset(uid for uid, row in state.fibers.items() if row.state is FiberState.ACTIVE)


def sigma(state: State, /) -> Store:
    """`σ_γ`, eq. 46 — the union over **ACTIVE** fibers only.

    Taking the union over ACTIVE fibers alone "is what lets a fiber cease to provide before it
    has withdrawn anything" (paper line 1688): once L-Leave or L-Divert has marked `n`, its
    table leaves `σ_γ` and no target view can name it, which is the ordering discipline of
    §4.2.2 and what keeps L-Unload's guard from deadlocking.
    """
    found: dict[Realm, Impl[Any]] = {}
    for row in state.fibers.values():
        if row.state is FiberState.ACTIVE:
            found.update(row.table)
    return frozendict(found)


def sigma_at(state: State, keys: AbstractSet[Key[Any, Any]], /) -> Store:
    """`σ_γ^S`, eq. 47 — the union over **every** fiber, restricted to `keys`.

    Distinct from `sigma` by which *fibers* contribute, not by which keys (Definition 51).
    """
    found: dict[Realm, Impl[Any]] = {}
    for row in state.fibers.values():
        for realm, impl in row.table.items():
            if impl.key in keys:
                found[realm] = impl
    return frozendict(found)


def _bindings(state: State, /) -> dict[Key[Any, Any], Any]:
    """`σ_γ^K` as the key-to-value map Definition 33 compares.

    Over **every** fiber (eq. 47, and Definition 51's "This is the coeffect projection
    Definition 33 is read at throughout this section"), and keyed by the binding's own key
    rather than by its realm: `Realm` is identity-equal, so a realm-keyed comparison would be an
    identity test wearing an equivalence's clothes, and the calculus binds every key at one
    shared realm anyway (paper line 1677).
    """
    return {impl.key: impl.value for row in state.fibers.values() for impl in row.table.values()}


def _target(state: State, uid: Uid, /) -> Target | NoTarget:
    """`target_n(γ)` (Definition 53, eq. 48), through `decisions.target_view`.

    The reuse is the point: the premise the oracle reads and the one Algorithm 5 Line 2 writes
    are one function, so the two can disagree about how the state is threaded and never about
    what the target *is*.
    """
    row = state.fibers[uid]
    return target_view(
        retired=row.retired,
        inject=row.inject.keys(),
        realms=_ONE_REALM,
        store=sigma(state),
        active=active_set(state),
    )


def _committed_view(state: State, uid: Uid, /) -> View | None:
    """L-Begin's `ω`: the bindings the declared keys resolve to, by reference (R-C).

    `decisions.resolve` and `decisions.target_view` read the same provider lookup, so
    `digest(_committed_view(γ, n)) == _target(γ, n)` holds by construction wherever the target
    is not ⊥ — which is what makes L-Begin's premise `ω = target_n(γ)` a single reading.
    """
    row = state.fibers[uid]
    return resolve(inject=row.inject, realms=_ONE_REALM, store=sigma(state), active=active_set(state))


def _recorded(row: Row, /) -> Target | NoTarget:
    """`ω_n` as the uid map a premise compares against a target, or ⊥ where there is none."""
    return NoTarget if row.committed is None else digest(row.committed)


def _reliances(state: State, /) -> tuple[Reliance, ...]:
    """One `Reliance` per row, projected as `decisions.relied` demands.

    `inject` is the row's **whole** `d_m` and `committed` is read off the same row at the same
    moment: a filtered `inject` beside a full view reads as relying on nobody and silently
    empties L-Unload's guard, which is the unsafe direction (§1.7's `Reliance`).
    """
    return tuple(
        Reliance(
            uid=uid,
            installed=row.state is not FiberState.INACTIVE,
            committed=row.committed,
            inject=frozenset(row.inject),
            realms=_ONE_REALM,
        )
        for uid, row in state.fibers.items()
    )


def _quiescence(state: State, /) -> tuple[Quiescence, ...]:
    """One `Quiescence` per row, for eq. 49 through `decisions.quiet`."""
    return tuple(
        Quiescence(
            uid=uid,
            state=row.state,
            has_outcome=row.outcome is not None,
            target=_target(state, uid),
            committed=_recorded(row),
        )
        for uid, row in state.fibers.items()
    )


def quiet(state: State, /) -> bool:
    """`quiet(γ)` (eq. 49) with §4.4's amendment, through `decisions.quiet`.

    Declared here although §1.8's table omits it, because §4.1 and U17's acceptance both read
    "`quiet()` agreeing with `calculus.quiet`" and Theorem 73(1) is stated as `¬quiet^t` implying
    that some lifecycle rule applies. It is a *projection* and not a second reading: the rows go
    to `decisions.quiet`, so the oracle and `Inspection.quiet()` answer the same function.

    **A quiescent state offers no lifecycle step**, a failed fiber included: eq. 49's INACTIVE
    line is relaxed for a row carrying an outcome (paper line 2911), and §4.4 withholds L-Begin
    from that same row in the same breath (lines 2909-2910), so the relaxation and the premise
    arrive together. Reading only the first — which an earlier draft of this module did — leaves
    `quiet(γ)` holding while `enabled(γ)` offers an L-Begin at the failed fiber, a step
    `decisions.decide_refresh` answers `"record"` for and the shell never takes.
    """
    return _rows_are_quiet(_quiescence(state))


def _claims(state: State, /) -> tuple[Claim, ...]:
    """One `Claim` per row, for O-Insert's last premise through `decisions.plan_insert`.

    Every row is another fiber's: O-Insert's `n ∉ dom(F_γ)` premise is checked first, so the
    registry the disjointness test is read against never holds the inserting fiber's own row
    (§1.7's `plan_insert`, on the missing `m ≠ n` conjunct).
    """
    return tuple(Claim(uid=uid, provide=row.provide, realms=_ONE_REALM) for uid, row in state.fibers.items())


def applicable(state: State, step: Step, /) -> bool:
    """Each rule's premises, exactly as printed (paper lines 1747-1878).

    §4.4 Failure amends two of them, and both amendments are taken here: `L-Divert-Fail` is the
    tenth rule, and **L-Begin requires an error-free fiber** (paper lines 2909-2910: "The
    outcome withholds re-entry: L-Begin is read as requiring an error-free fiber, so an effect
    function that raised is not retried against an unchanged environment"). Taking the one
    without the other is what an earlier draft of this module did, and it left the oracle
    offering an L-Begin at a fiber the shell will never re-enter — `decisions.decide_refresh`
    answers `"record"` for a failed fiber for ever — while `quiet` called that same fiber
    settled. With both, Theorem 73(1) reads as printed in both directions at a failed fiber: it
    is quiet, and no lifecycle rule applies to it. Its only exit is §4.4's revision composite,
    whose O-Insert writes a fresh row carrying no outcome (paper line 2912).

    Four readings the print leaves to an implementer, each recorded where it is taken:

    - **L-Iter and L-Finish split on the continuation**, `𝖩𝗎𝗌𝗍(i′)` against `𝖭𝗈𝗍𝗁𝗂𝗇𝗀`: more than
      one iteration remaining is L-Iter, one or none is L-Finish. "None" lands there rather than
      nowhere because `ℑΓ` contains the unit (Definition 17), whose one iteration yields
      `(γ, idΓ, 𝖭𝗈𝗍𝗁𝗂𝗇𝗀)` — a component with no stages *is* the unit and must still be able to
      finish, where refusing both rules would strand it in `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀` and falsify Theorem 73(1)
      against a program the grammar admits.
    - **L-Divert's premise on the iteration is a disjunction** (paper line 1870), satisfied by
      `(δ, h) = (γ, idΓ)` outright, so the aborting alternative needs no iteration to be
      holding and `landing=True` with nothing remaining is the unit landing.
    - **`L-Divert-Fail` is L-Divert with the premise on the target view dropped** (paper line
      2905), so it applies at any `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀` fiber: "the iteration rather than the environment
      choosing the abort". It carries an error of `Ξ` and the premises keep that: a step with
      `error=None` is no raise, and admitting one would make `L-Divert-Fail` an aborting
      L-Divert wearing another name — one that writes `outcome ← ⊥` over whatever the row held.
    - **A forward step needs its iteration to yield** (`_yields`), which is the third premise of
      L-Iter and L-Finish and the second alternative of L-Divert's disjunction read at the one
      form that can fail to: Definition 52's instantiation, whose O-Insert premises the name it
      records may refuse.
    """
    row = state.fibers.get(step.uid)
    match step.rule:
        case "O-Insert":
            if step.insert is None or row is not None:
                return False
            if not (step.parent is Root or step.parent in state.fibers):
                return False
            return plan_insert(step.insert.provide, _ONE_REALM, _claims(state)) is None
        case "O-Retire":
            return row is not None
        case "O-Remove":
            if row is None or not (row.retired and row.state is FiberState.INACTIVE and not row.table):
                return False
            return not any(other.parent == step.uid for other in state.fibers.values())
        case "L-Begin":
            if row is None or row.state is not FiberState.INACTIVE or row.outcome is not None:
                return False
            return _target(state, step.uid) is not NoTarget
        case "L-Iter":
            if row is None or row.state is not FiberState.LOADING or not _landing(state, row):
                return False
            return _target(state, step.uid) == _recorded(row) and len(row.remaining) > 1
        case "L-Finish":
            if row is None or row.state is not FiberState.LOADING or not _landing(state, row):
                return False
            return _target(state, step.uid) == _recorded(row) and len(row.remaining) <= 1
        case "L-Divert":
            if row is None or row.state is not FiberState.LOADING:
                return False
            if step.landing and not _landing(state, row):
                return False
            return _target(state, step.uid) != _recorded(row)
        case "L-Leave":
            if row is None or row.state is not FiberState.ACTIVE:
                return False
            return _target(state, step.uid) != _recorded(row)
        case "L-Unload":
            if row is None or row.state is not FiberState.UNLOADING:
                return False
            return not relied(step.uid, _reliances(state))
        case "L-Divert-Fail":
            return row is not None and row.state is FiberState.LOADING and step.error is not None


def state_map(state: State, step: Step, /) -> State:
    """`Ψ^t` (Definition 58, eq. 52).

    `pr₁ ∘ i` at L-Iter, L-Finish and a landing L-Divert; `g` at L-Unload; `idΓ` at every other
    rule — including an aborting L-Divert and `L-Divert-Fail`, which is one (paper line 2905).
    It writes tables and the entry an instantiation adds, and no control field of a fiber
    already present save the one `τ` an O-Retire inverse writes (Lemma 59, Definition 55).
    """
    row = state.fibers.get(step.uid)
    if row is None:
        return state
    match step.rule:
        case "L-Iter" | "L-Finish" if row.remaining:
            return _iteration(state, step.uid, row.remaining[0])
        case "L-Divert" if step.landing and row.remaining:
            return _iteration(state, step.uid, row.remaining[0])
        case "L-Unload":
            return _apply_accumulator(state, step.uid)
        case _:
            return state


def _edited(state: State, step: Step, row: Row, /) -> Row:
    """The bracket's writes on the one row the step acts on (Table 1's fifth column).

    `outcome` is monotone the way `τ` is: `L-Divert-Fail` is the one rule that writes one and it
    writes the `Ξ` its step carries, never `⊥` over what the row already held. Nothing returns
    an outcome to `⊥` — "a retry is a revision: the reinserted fiber of the Configuration
    paragraph starts without an outcome" (paper line 2912), and that fresh row is an O-Insert's.
    """
    match step.rule:
        case "O-Retire":
            return replace(row, retired=True)
        case "L-Begin":
            return replace(
                row,
                state=FiberState.LOADING,
                remaining=_program(row.apply),
                accumulator=(),
                committed=_committed_view(state, step.uid),
            )
        case "L-Iter":
            new = _inverse(row.remaining[0]) if row.remaining else None
            return replace(row, remaining=row.remaining[1:], accumulator=_fold(row.accumulator, new))
        case "L-Finish":
            new = _inverse(row.remaining[0]) if row.remaining else None
            return replace(
                row, state=FiberState.ACTIVE, remaining=(), accumulator=_fold(row.accumulator, new)
            )
        case "L-Divert":
            new = _inverse(row.remaining[0]) if step.landing and row.remaining else None
            return replace(
                row, state=FiberState.UNLOADING, remaining=(), accumulator=_fold(row.accumulator, new)
            )
        case "L-Leave":
            return replace(row, state=FiberState.UNLOADING)
        case "L-Unload":
            return replace(row, state=FiberState.INACTIVE, remaining=(), accumulator=(), committed=None)
        case "L-Divert-Fail":
            return replace(
                row,
                state=FiberState.UNLOADING,
                remaining=(),
                outcome=row.outcome if step.error is None else step.error,
            )
        case "O-Insert" | "O-Remove":
            return row


def edit(state: State, step: Step, /) -> State:
    """`edit^t` (Definition 58, eq. 53) — Table 1's write inventory.

    The bracket read as a function: it assigns to the fields the fifth column of Table 1 names
    "the values the premises computed at `γ^t`" and writes nothing else. `apply_step` is what
    composes it with `Ψ^t`; called on its own it is `edit^t` evaluated at the state it is
    handed, which is what Theorem 68 and Lemma 78 need of it.

    Every value it assigns is a function of `(step, γ)` alone. The two that look like they are
    not — the inverse `h` an iteration yields and the name an instantiation drew — are carried
    on the `Stage` itself, which is why `apply_step` is `edit ∘ state_map` exactly rather than
    up to whatever `Ψ^t` has already moved.
    """
    if step.rule == "O-Insert":
        if step.insert is None or step.uid in state.fibers:
            return state
        fresh = Row(
            inject=step.insert.inject,
            provide=step.insert.provide,
            apply=step.insert.apply,
            parent=step.parent,
            table=frozendict(),
            retired=False,
            state=FiberState.INACTIVE,
            remaining=(),
            accumulator=(),
            committed=None,
        )
        return State(
            fibers=frozendict({**state.fibers, step.uid: fresh}),
            next_uid=max(state.next_uid, step.uid + 1),
        )
    row = state.fibers.get(step.uid)
    if row is None:
        return state
    if step.rule == "O-Remove":
        kept = {uid: other for uid, other in state.fibers.items() if uid != step.uid}
        return State(fibers=frozendict(kept), next_uid=state.next_uid)
    return _replace_row(state, step.uid, _edited(state, step, row))


def apply_step(state: State, step: Step, /) -> State:
    """The conclusion, factored as Definition 58's `γ^{t+1} = edit^t(Ψ^t(γ^t))`.

    Total in `(state, step)`: it performs the conclusion whether or not the premises hold, which
    is what lets Theorem 68 and Lemma 78 evaluate a step away from the state it was taken at
    (paper lines 2023-2024). `applicable` is the premise half, and `trace.replay` is what holds
    a retained step to it.
    """
    return edit(state_map(state, step), step)


def _refused(state: State, uid: Uid, /) -> bool:
    """Whether `n` is at its committed view holding an iteration that does not yield.

    Without this fiber's raise the state is stuck, against Theorem 73(1): L-Iter and L-Finish
    lack their third premise (`_yields`) and L-Divert its second. Away from `ω` an aborting
    L-Divert applies, and the shell's guard takes it before the iteration ever runs.
    """
    row = state.fibers[uid]
    return (
        row.state is FiberState.LOADING and not _landing(state, row) and _target(state, uid) == _recorded(row)
    )


def enabled(state: State, /) -> tuple[Step, ...]:
    """Every applicable lifecycle step; the no-deadlock search of Theorem 73(1).

    The six rules of `_LIFECYCLE`, with both of L-Divert's alternatives, and `L-Divert-Fail`
    only where an iteration cannot yield (`_refused`): there the raise is the iteration's own
    and no other rule applies, where elsewhere whether it raises is not for a schedule to
    choose. The order is the registry's own and carries no meaning: "the rules are
    nondeterministic ... the relation commits to no order among them" (paper lines 1913-1914),
    so a caller picks from this tuple and a test may not assert its order.
    """
    found: list[Step] = []
    for uid in state.fibers:
        for rule in _LIFECYCLE:
            landings = (True, False) if rule == "L-Divert" else (True,)
            found.extend(step for landing in landings if applicable(state, step := Step(rule, uid, landing)))
        if _refused(state, uid):
            found.append(Step("L-Divert-Fail", uid, error=_REFUSAL))
    return tuple(found)


def well_formed(state: State, /) -> bool:
    """Definition 63's four clauses, checked after every step, not only at quiescence (Thm 64).

    **It needs no exemption for a failed row, and must not be given one.** R-G leaves a failed
    fiber at `θ = 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` with a recomputed, possibly non-⊥ `target`, which could look
    like a violation; it is not. `target` appears in no clause, and clauses (3) and (4) are
    both guarded by `installed_n`, which is false for an INACTIVE fiber; clauses (1) and (2)
    read `π` and `p`, which a failure never touches. An implementer who "fixed" it with an
    exemption would weaken Theorem 64 for every fiber.
    """
    fibers = state.fibers
    for uid, row in fibers.items():
        if not (row.parent is Root or row.parent in fibers):
            return False
        if any(other_uid != uid and row.provide & other.provide for other_uid, other in fibers.items()):
            return False
        if row.state is FiberState.INACTIVE:
            continue
        if row.committed is None or frozenset(row.committed) != frozenset(row.inject):
            return False
        for impl in row.committed.values():
            provider = fibers.get(impl.fiber.uid)
            if provider is None or provider.state is FiberState.INACTIVE:
                return False
    return True


def precedence(components: Iterable[Component[Any]], /) -> frozendict[str, frozenset[str]]:
    """`n ≺ m ≔ p_n ∩ d_m ≠ ∅` (Definition 72), keyed by component name.

    The design states the signature as `-> frozendict[...]` without fixing the index; a
    component has no uid before it is instantiated, so the graph is over names. `graph[n]` is
    `{m : n ≺ m}`, the components `n` may provide a key to.

    Definition 72's names are unique and a component's is not (it defaults to its function's),
    so each component of `components` is a vertex of its own: one whose name an earlier one has
    is keyed `name#2`, `name#3`, and so on. Sharing a vertex would drop one's edges, or make a
    cycle of two chains.

    Self-edges are kept: `n ≺ n` "hold[s] of a component that declares a key it provides itself"
    (paper lines 2532-2533), and it is a cycle like any other — which is the whole content of
    acyclicity being an assumption rather than a consequence.
    """
    rows: dict[str, Component[Any]] = {}
    for component in components:
        label, seen = component.name, 1
        while label in rows:
            seen += 1
            label = f"{component.name}#{seen}"
        rows[label] = component
    return frozendict(
        {
            label: frozenset(after for after, other in rows.items() if one.provide & frozenset(other.inject))
            for label, one in rows.items()
        }
    )


def acyclic(graph: frozendict[str, frozenset[str]], /) -> frozenset[str] | None:
    """Return a cycle, or `None`.

    An **assumption** of Theorems 73 and 80, not something either delivers; nothing in the
    runtime checks it (X-3). The names returned are the ones on one cycle it found, which is
    enough to report; a graph may hold several and this says nothing about which.
    """
    done: set[str] = set()
    for start in sorted(graph):
        if start in done:
            continue
        path: list[str] = [start]
        pending: list[list[str]] = [sorted(graph.get(start, frozenset()), reverse=True)]
        while path:
            if not pending[-1]:
                done.add(path.pop())
                pending.pop()
                continue
            node = pending[-1].pop()
            if node in path:
                return frozenset(path[path.index(node) :])
            if node in done:
                continue
            path.append(node)
            pending.append(sorted(graph.get(node, frozenset()), reverse=True))
    return None


def support(state: State, /) -> frozenset[Uid]:
    """`A` of Definition 74, the recursion along `⊲` over `(τ, π, d, p)` alone.

    Built **upward from `∅`** to a fixpoint. Both clauses of eq. 62 are positive in `A`, so the
    recursion has a least and a greatest solution and the two differ exactly where `⊲` is not
    well founded — a mutual-provider pair reads as supported under the greatest and as
    unsupported under the least. Definition 74 is a recursion along `⊲` (Lemma 75), which is an
    inductive reading, and the least solution is also the one that matches the runtime: §6.5's
    cycle leaves both fibers INACTIVE for ever. Where `⊲` is well founded the two coincide,
    which is the only case Lemma 75 and Lemma 77 are stated at.
    """
    supported: frozenset[Uid] = frozenset()
    while True:
        grown = frozenset(
            uid
            for uid, row in state.fibers.items()
            if uid not in supported
            and not row.retired
            and (row.parent is Root or row.parent in supported)
            and all(any(key in state.fibers[m].provide for m in supported) for key in row.inject)
        )
        if not grown:
            return supported
        supported |= grown


def _restrict(
    bindings: dict[Key[Any, Any], Any], keys: AbstractSet[Key[Any, Any]], /
) -> dict[Key[Any, Any], Any]:
    """`σ|_S` — the bindings at the keys of `S` (Definition 33's restriction)."""
    return {key: value for key, value in bindings.items() if key in keys}


def _values_equiv(left: dict[Key[Any, Any], Any], right: dict[Key[Any, Any], Any], eq: EqLookup, /) -> bool:
    """Definition 33 / eq. 34 on two coeffect projections, through each key's own `≃_k`."""
    if frozenset(left) != frozenset(right):
        return False
    return all(eq(key)(value, right[key]) for key, value in left.items())


def _stage_equiv(left: Stage, right: Stage, eq: EqLookup, /) -> bool:
    """One iteration against another, its payload read through its key's own `≃_k`."""
    if (left.kind, left.key, left.uid, left.op) != (right.kind, right.key, right.uid, right.op):
        return False
    if (left.spec is None) != (right.spec is None):
        return False
    if left.spec is not None and right.spec is not None:
        if (left.spec.inject, left.spec.provide) != (right.spec.inject, right.spec.provide):
            return False
        if not _tokens_equiv(left.spec.apply, right.spec.apply, eq):
            return False
    if left.key is None or left.op is not None:  # an `op`'s value is its argument, not one of `𝒱_k`
        return bool(left.value == right.value and left.restore == right.restore)
    same = eq(left.key)
    return bool(same(left.value, right.value)) and bool(same(left.restore, right.restore))


def _tokens_equiv(left: object, right: object, eq: EqLookup, /) -> bool:
    """`e_n`, a remaining iterator or an accumulator against its counterpart, up to `≃`.

    eq. 54 compares `{θ, τ, π, d, p, e}`, and paper line 2043 says of the two fields of function
    type among them — "`e_n` and the `g` inside `θ_n`" — that they are "compared as Definition 34
    compares maps and iterators", which is up to `≃` and never by `==`. Definition 34's
    extensionality cannot be decided over a symbolic program, so the reading taken here is
    stage for stage, with a stage's payload read through its key's `≃_k` and everything else by
    equality: a `kind`, a `key`, a drawn name and a declaration are what Definition 34 compares
    by equality anyway, and `value`/`restore` are store values, which lines 2416-2419 forbid
    comparing any other way. Without it an operation's inverse — which carries the value it
    displaced — separates two states that `≃_K` identifies, and every §4.3 property stated up
    to `≃` would fail at a key whose equivalence forgets its value.

    A token neither side can interpret is compared by equality, which is all a reference model
    can say about it.
    """
    if isinstance(left, tuple) and isinstance(right, tuple):
        if len(left) != len(right):
            return False
        return all(_tokens_equiv(one, other, eq) for one, other in zip(left, right, strict=True))
    if isinstance(left, Stage) and isinstance(right, Stage):
        return _stage_equiv(left, right, eq)
    if isinstance(left, Stage) or isinstance(right, Stage):
        return False
    return bool(left == right)


def _controls_equiv(a: State, b: State, eq: EqLookup, /) -> bool:
    """eq. 54's second and third conjuncts: the registry domain and every control field.

    `{θ, τ, π, d, p, e}` per fiber, where `θ`'s constituents are the remaining iterator, the
    accumulator and the committed view — the last compared as a map of *names* (its `digest`),
    since `ω : d_n → 𝔑` and an `Impl`'s own identity is no part of it. §4.4's `outcome` joins
    them as the one control field the port carries beside `θ` (R-G), compared by equality as
    "a field of any other type" is (paper line 2044).

    The two fields of function type, `e` and the accumulator inside `θ`, go through
    `_tokens_equiv` rather than `==`; the rest are equality.

    `State.next_uid` is deliberately not compared: it is an allocator, and "a monotone allocator
    is not rewound" (paper line 2417) is the very thing these relations forget.
    """
    if frozenset(a.fibers) != frozenset(b.fibers):
        return False
    for uid, left in a.fibers.items():
        right = b.fibers[uid]
        if (left.state, left.retired, left.outcome, left.parent) != (
            right.state,
            right.retired,
            right.outcome,
            right.parent,
        ):
            return False
        if (left.inject, left.provide) != (right.inject, right.provide):
            return False
        if not _tokens_equiv(left.apply, right.apply, eq):
            return False
        if not _tokens_equiv(left.remaining, right.remaining, eq):
            return False
        if not _tokens_equiv(left.accumulator, right.accumulator, eq):
            return False
        if _recorded(left) != _recorded(right):
            return False
    return True


def store_equiv(a: State, b: State, eq: EqLookup, /) -> bool:
    """`≃_K` — compares the tables through each key's own `≃_k` and ignores every control field.

    Read at `σ_γ^K` (eq. 47, every fiber), which Definition 51 fixes as "the coeffect projection
    Definition 33 is read at throughout this section". Reading it at `σ_γ` instead would make
    L-Leave move it — a rule that writes one control field and no binding — and Lemma 59's and
    Theorem 68's accounting with it.
    """
    return _values_equiv(_bindings(a), _bindings(b), eq)


def store_equiv_at(a: State, b: State, keys: AbstractSet[Key[Any, Any]], eq: EqLookup, /) -> bool:
    """`≃_S` — `store_equiv` restricted to `keys` (eq. 54)."""
    return _values_equiv(_restrict(_bindings(a), keys), _restrict(_bindings(b), keys), eq)


def state_equiv(a: State, b: State, eq: EqLookup, /) -> bool:
    """`≃` — `≃_K` plus the registry domain and the control fields (Definition 33 lifted)."""
    return store_equiv(a, b, eq) and _controls_equiv(a, b, eq)


def projection_equiv(a: State, b: State, keys: AbstractSet[Key[Any, Any]], eq: EqLookup, /) -> bool:
    """The projection of `≃` onto `keys`, which the §4.3 property tests compare at."""
    return store_equiv_at(a, b, keys, eq) and _controls_equiv(a, b, eq)


def vestigial(state: State, /) -> frozenset[Uid]:
    """Lemma 62's entries no premise and no projection can see.

    Retired, `𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾`, empty-tabled and childless — and still visible to an O-Insert
    drawing the name `n` or claiming a key of `p_n`, which is Lemma 62(2)'s exception and why
    `Runtime.remove` exists.
    """
    return frozenset(
        uid
        for uid, row in state.fibers.items()
        if row.retired
        and row.state is FiberState.INACTIVE
        and not row.table
        and not any(other.parent == uid for other in state.fibers.values())
    )


def _rename_stages(tokens: tuple[object, ...], image: Mapping[Uid, Uid], /) -> tuple[object, ...]:
    """A program or an accumulator under a uid bijection.

    Lemma 61 replaces "every name occurring in a `π_m` or an `ω_m`"; a symbolic accumulator
    names fibers too — an instantiation's stage carries the name it draws and its inverse the
    name it retires — so those move with the rest, or a renamed state would retire a fiber that
    is no longer there.

    **Every** name, which means through an instantiation's `Spec` as well: the component it
    instantiates carries a program of its own, and a name occurring there is a name of the same
    `𝔑` (Definition 50). Moving the outer stage and leaving the inner one is the half-renaming
    an earlier draft of this module did, and it makes `rename` not a group action.
    """
    renamed: list[object] = []
    for token in tokens:
        stage = _stage(token)
        if stage is None:
            renamed.append(token)
            continue
        spec = stage.spec
        renamed.append(
            replace(
                stage,
                uid=None if stage.uid is None else image.get(stage.uid, stage.uid),
                spec=None if spec is None else replace(spec, apply=_rename_stages(spec.apply, image)),
            )
        )
    return tuple(renamed)


def rename(state: State, bijection: Mapping[Uid, Uid], /) -> State:
    """Lemma 61's equivariance under a uid bijection, as an operation rather than an assertion.

    Theorem 80's "up to a uid renaming" is then a computation. A name the mapping does not move
    stays where it is, so a partial mapping is the bijection extended by the identity.

    The mapping has to be **injective on `dom(F_γ)`**, and that is checked rather than assumed:
    Lemma 61 is stated for a bijection `χ : 𝔑 → 𝔑`, and a mapping that sends two names to one
    would silently drop a row and hand a caller a smaller registry to compare — the one failure
    mode of a renaming that a `≃` comparison afterwards cannot see. A partial mapping collides
    with the identity too (`{1: 2}` at a state holding 2), which is why the check is on the
    images of the state's own names and not on the mapping alone.
    """
    images = [bijection.get(uid, uid) for uid in state.fibers]
    if len(frozenset(images)) != len(images):
        raise ValueError(
            f"a uid renaming must be injective on dom(F_γ): {sorted(state.fibers)} map to "
            f"{sorted(images)}, so two names meet — pass a bijection, extending it over the "
            "names the mapping leaves where they are"
        )

    def moved(uid: Uid, /) -> Uid:
        return bijection.get(uid, uid)

    def moved_impls[T](table: frozendict[T, Impl[Any]], /) -> frozendict[T, Impl[Any]]:
        return frozendict(
            {at: replace(impl, fiber=_as_fiber(moved(impl.fiber.uid))) for at, impl in table.items()}
        )

    fibers = {
        moved(uid): replace(
            row,
            parent=row.parent if row.parent is Root else moved(row.parent),
            table=moved_impls(row.table),
            committed=None if row.committed is None else moved_impls(row.committed),
            apply=_rename_stages(row.apply, bijection) if isinstance(row.apply, tuple) else row.apply,
            remaining=_rename_stages(row.remaining, bijection),
            accumulator=_rename_stages(row.accumulator, bijection),
        )
        for uid, row in state.fibers.items()
    }
    return State(
        fibers=frozendict(fibers),
        next_uid=max([state.next_uid, *(uid + 1 for uid in fibers)]),
    )
