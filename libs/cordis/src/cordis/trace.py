"""Histories as values (DESIGN.md §1.8b; §4.3's transpositions, deletions and replays).

`calculus` can assert Theorem 64 and Lemma 59 one step at a time. Four results cannot be
stated that way at all, because they are stated over **traces**: Theorem 68 compares the
accumulator at `γ^u` against a *counterfactual replay with fiber `n`'s own steps deleted*;
Lemma 78 transposes two adjacent steps; Lemma 79 erases a closed episode; Theorem 80(1)
canonicalises a trace. None of them is expressible against mutable fibers and asyncio tasks,
which is exactly why the present package's invariants test can only assert at `settle()`
points. This module is the missing primitive set, and it is pure.

Five readings this module fixes, each one a place the design or the paper leaves a choice —
the last of them a correction to §1.8b rather than a choice inside it:

- **An `Episode` is indexed by step, not by state.** Definition 58's `[b, u]` are *state*
  indices — the interval throughout which `installed_n` holds — so the L-Begin that opens the
  episode is `step^{b-1}` and the L-Unload that closes it is `step^u`. `Episode.begin` is that
  L-Begin's **step** index (`b - 1`) and `Episode.end` that L-Unload's (`u`), which is what
  makes §1.8b's gloss of `delete_episode` ("drop every step acting on `uid` within
  `[begin, end]`") literally true and what makes an episode a slice of `Trace.steps`. The
  installed states of an episode are therefore `states(trace)[begin + 1 : end + 1]`, and
  Theorem 68's `γ^b` is `states(trace)[episode.begin + 1]`.
- **An episode the trace did not open is not reported.** Definition 58 requires `b > 0` and
  `¬installed^{b-1}`, "the empty `F^0` leaving no fiber installed at the outset". A `Trace`
  whose `initial` already holds an installed fiber is inside a span the trace neither opened
  nor can name an L-Begin for, so `episodes` reports no `Episode` for it rather than inventing
  a step index for an L-Begin that is not in the trace.
- **`writes` is an inventory of fibers present at both ends.** Lemma 59 is stated "for every
  step `t` and all fibers `m, n` **present at `γ^t`**", and `CellKind` names no cell for
  `dom(F_γ)` — which is Table 1's fifth column at O-Insert and O-Remove alone. So a fiber that
  enters or leaves contributes no `Cell`, `table1("O-Insert")` and `table1("O-Remove")` are
  **empty**, and "an O-Insert writes nothing on any fiber already there" becomes a checked
  property rather than a vacuous one.
- **`table1`'s rows are the fifth column read at `θ`'s constituents, plus Table 1's note.**
  The fifth column names `θ_n`, whose constituents are the lifecycle tag, the remaining
  iterator, the accumulator and the committed view; a row keeps only those its own second and
  third columns can *move*, so an L-Iter's row carries no `"state"` (`𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀` to
  `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀`) and no `"committed"` (every rule but L-Begin and L-Unload "carries the `ω` of
  its premise into its conclusion unchanged", paper line 2101). The note of lines 2051-2053 is
  part of the table and adds two writes the fifth column names nowhere: every rule whose `Ψ^t`
  is not `idΓ` writes tables, and an L-Unload whose accumulator retires an instantiated fiber
  writes that fiber's `τ`.

- **`Violation` is not `frozen=True`, and it defines `__str__`.** §1.8b's table fixes the
  declaration as a frozen dataclass, which an exception cannot be: a frozen `__setattr__`
  refuses the `__traceback__` assignment `contextlib`'s `__exit__` makes from Python, so a
  frozen `Violation` raised inside any `@contextlib.contextmanager` body arrives as a
  `FrozenInstanceError` naming no clause. `__str__` is the other half — a dataclass never
  calls `Exception.__init__`, so without it an escaping `Violation` renders as the bare word
  `cordis.trace.Violation` and the clause it carries is invisible in every traceback. The
  class's own docstring has the detail; `test_violation_names_its_clause_where_a_reader_sees_it`
  pins both.

Three constraints `calculus` imposes here, inherited with the code (§1.8b):

- **A `Step` is `==`-comparable but not reliably hashable**, so `transpose`, `canonicalise` and
  `delete_episode` key on a **trace index** throughout and never put a `Step` in a set.
- An uninterpretable token in `Row.apply`/`Row.remaining` is the unit iteration; the place to
  make that loud is `calculus._yields`, not a caller here.
- `calculus.rename` raises `ValueError` on a mapping that is not injective on `dom(F_γ)`, so
  Theorem 80's bijection search pre-filters or catches.

Everything here is pure, and every result is read at the equivalence the paper states it at:
`≃_K` compares the tables through each key's own `≃_k` and ignores the control fields, which is
why `replay`'s answer is compared with `calculus.store_equiv` and not with `==`.
"""

from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, Literal

from cordis.calculus import (
    Row,
    Rule,
    Stage,
    State,
    Step,
    active_set,
    applicable,
    apply_step,
    sigma,
    well_formed,
)
from cordis.decisions import target_view
from cordis.keys import Key, NoTarget, Uid
from cordis.model import FiberState, Realms, Target

__all__ = [
    "Cell",
    "CellKind",
    "Episode",
    "Trace",
    "Violation",
    "bound",
    "canonicalise",
    "delete_episode",
    "episodes",
    "replay",
    "states",
    "table1",
    "transpose",
    "writes",
]

CellKind = Literal[
    "inject",
    "provide",
    "apply",
    "parent",
    "table",
    "retired",
    "state",
    "remaining",
    "accumulator",
    "committed",
    "outcome",
]
"""One writable cell of a `calculus.Row` — the columns of Table 1."""


@dataclass(frozen=True, slots=True)
class Trace:
    """A history `γ^0, step^0, γ^1, …` (Definition 58).

    Stored as its seed plus its steps because every state between is a function of them.
    """

    initial: State
    steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class Episode:
    """One fiber's L-Begin→L-Unload span; `end is None` is an open episode.

    Lemma 79's "closed episode" and Theorem 70's "strictly brackets" are both read off these.

    `begin` and `end` are **step** indices: `trace.steps[begin]` is the L-Begin that opens the
    span and `trace.steps[end]` the L-Unload that closes it, so the span is the slice
    `trace.steps[begin : end + 1]` and the states throughout which `installed_n` holds are
    `states(trace)[begin + 1 : end + 1]`. Definition 58's own `[b, u]` are the state indices,
    `b = begin + 1` and `u = end`; the shift is why Theorem 68's `γ^b` is read at
    `begin + 1` and why `delete_episode`'s range is `[begin, end]` as printed.
    """

    uid: Uid
    begin: int
    end: int | None


@dataclass(frozen=True, slots=True)
class Cell:
    """One written cell of one row, as data."""

    uid: Uid
    kind: CellKind


@dataclass(slots=True)
class Violation(Exception):
    """A failed check carrying **the paper clause it failed**.

    So a report names "Lemma 59(5), paper.txt:2088" rather than an assertion line number —
    which is what `__str__` is for. A dataclass's `__init__` never calls `Exception.__init__`,
    so `args` stays empty and the default rendering of an escaping `Violation` is the bare word
    `cordis.trace.Violation`: the three fields, the whole reason the class exists, invisible in
    every traceback and every pytest report a reader ever sees.

    **Not `frozen=True`**, which §1.8b's design table asks for and which an exception cannot
    have: the generated `__setattr__` refuses *any* assignment, and the interpreter assigns
    `__traceback__` from Python in `contextlib._GeneratorContextManagerBase.__exit__`, so a
    `Violation` raised inside any `@contextlib.contextmanager` body is swallowed and re-raised
    as a `FrozenInstanceError` naming no paper clause at all. The escape a frozen dataclass
    normally takes is not open here either — `@dataclass(frozen=True)` raises `TypeError` on a
    class that defines its own `__setattr__`. What `frozen=True` was buying is the value
    semantics, and `slots=True` plus the generated `__eq__` keep those; what it takes with it is
    `__hash__`, which nothing in the paper's results or this package needs of a failed check.
    """

    claim: str
    citation: str
    detail: str

    def __str__(self) -> str:
        """`claim (citation): detail` — the one line a traceback has room for."""
        return f"{self.claim} ({self.citation}): {self.detail}"


_ONE_REALM: Realms = frozendict()
"""§4.1's one shared realm: the empty `ρ`, which is the table `calculus` reads every key at.

`target_view` is reached for directly rather than through `calculus` because `calculus`'s own
projection of it is private and `under-exposed-access` includes tests; `decisions` is in this
module's gate row for exactly this reason (§3.1)."""

_ACTIVATION: tuple[Rule, ...] = ("L-Begin", "L-Iter", "L-Finish")
"""Lemma 78(1)'s "activation rule", as the lemma names them (paper line 2723).

L-Divert, L-Leave and L-Unload are **not** among them, which is the whole reason a trace
holding a closing episode has a `canonicalise` fixpoint short of Theorem 80(1)'s form."""

_ORCHESTRATION: tuple[Rule, ...] = ("O-Insert", "O-Retire", "O-Remove")
"""The three rules of §4.2.1, whose `Ψ^t` is `idΓ` — Lemma 78(2)'s second step."""

_EPISODIC: tuple[Rule, ...] = (
    "L-Begin",
    "L-Iter",
    "L-Finish",
    "L-Divert",
    "L-Leave",
    "L-Unload",
    "L-Divert-Fail",
)
"""The steps an episode is made of: the six lifecycle rules and §4.4's failure route.

An orchestration step is **not** one of them even where it falls inside an episode's span,
which is what `delete_episode` turns on; `L-Divert-Fail` is, because §1.8 makes it an ordinary
`Step` that `replay`, `transpose` and `delete_episode` treat like any other."""

_TABLE1: frozendict[Rule, frozenset[CellKind]] = frozendict(
    {
        "O-Insert": frozenset(),
        "O-Retire": frozenset({"retired"}),
        "O-Remove": frozenset(),
        "L-Begin": frozenset({"state", "remaining", "accumulator", "committed"}),
        "L-Iter": frozenset({"remaining", "accumulator", "table"}),
        "L-Finish": frozenset({"state", "remaining", "accumulator", "table"}),
        "L-Divert": frozenset({"state", "remaining", "accumulator", "table"}),
        "L-Leave": frozenset({"state"}),
        "L-Unload": frozenset({"state", "remaining", "accumulator", "committed", "table", "retired"}),
    }
)
"""Table 1 (paper lines 2056-2068) with its note (lines 2051-2053), one row per rule of `NINE`.

The two writes the note adds, and the fifth column names nowhere: `"table"` wherever `Ψ^t` is
not `idΓ` (L-Iter, L-Finish, L-Divert and L-Unload), since "a table moves only inside a `Ψ^t`"
is Lemma 59(1) and a `Ψ^t` writes `σ_n` and the values other tables hold at keys of `d_n`; and
`"retired"` at L-Unload, where "an L-Unload whose accumulator retires one carries those of the
O-Retire row" — the retired fiber being an instantiated child, which is a fiber present at both
ends and so a `Cell` of its own.

`"state"`, `"remaining"`, `"accumulator"` and `"committed"` are `θ_n`'s four constituents, and
a row carries one only where its own second and third columns move it. An L-Iter's `θ^{t+1}` is
`𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀(i′, g ∘ h, ω)` against a `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀(i, g, ω)`, so neither the tag nor the view can
move there — a refinement of the printed column, and the direction that makes the check bite.

An inverse form in a `Row.remaining` ("restrict" or "retire") is outside Definition 56's
grammar, and `calculus` writes nothing for one run forward, so no row needs the `τ` such an
iteration would have written."""


def _run(initial: State, steps: tuple[Step, ...], /) -> tuple[State, ...]:
    """The induced states with no premise checked — `apply_step` is total (paper line 2023).

    The unchecked half of `states`, used wherever a function needs the states a trace passes
    through without asserting that the trace is a history: `bound`'s budget, `transpose`'s and
    `delete_episode`'s read of the state a step was taken at, and the seed of a windowed
    `replay`.
    """
    reached = [initial]
    for step in steps:
        reached.append(apply_step(reached[-1], step))
    return tuple(reached)


def _installed(state: State, uid: Uid, /) -> bool:
    """`installed_n(γ)` — `θ_n ≠ 𝖨𝗇𝖺𝖼𝗍𝗂𝗏𝖾` at a name the registry holds (Definition 49)."""
    row = state.fibers.get(uid)
    return row is not None and row.state is not FiberState.INACTIVE


def _cells(row: Row, /) -> frozendict[CellKind, object]:
    """One row as Table 1's columns, keyed by cell.

    Written out rather than read with `getattr` so that a cell this module cannot name is a
    type error here instead of a silently unchecked field in `writes`.
    """
    columns: dict[CellKind, object] = {
        "inject": row.inject,
        "provide": row.provide,
        "apply": row.apply,
        "parent": row.parent,
        "table": row.table,
        "retired": row.retired,
        "state": row.state,
        "remaining": row.remaining,
        "accumulator": row.accumulator,
        "committed": row.committed,
        "outcome": row.outcome,
    }
    return frozendict(columns)


def _instantiated(state: State, step: Step, /) -> frozenset[Uid]:
    """The names the step's `Ψ^t` draws — Definition 52's instantiation, if it takes one.

    Read off the iteration the rule is about to perform (`row.remaining[0]` at an L-Iter, an
    L-Finish or a landing L-Divert), because "the rule draws the name" from the stage itself
    (`calculus.Stage.uid`). That is what Lemma 78(2)'s "step `t` does not instantiate `n`" and
    Lemma 79's set `R` both read.
    """
    forward = step.rule in ("L-Iter", "L-Finish") or (step.rule == "L-Divert" and step.landing)
    row = state.fibers.get(step.uid)
    if not forward or row is None or not row.remaining:
        return frozenset()
    token = row.remaining[0]
    if isinstance(token, Stage) and token.kind == "instantiate" and token.uid is not None:
        return frozenset({token.uid})
    return frozenset()


def _targets(state: State, /) -> frozendict[Uid, Target | NoTarget]:
    """`target_n(γ)` at every name the registry holds (Definition 53, eq. 48).

    Through the same `decisions.target_view` the rules' premises read, at §4.1's one shared
    realm, so `bound`'s `V(n)` counts the turns of the very value L-Begin writes.
    """
    store = sigma(state)
    active = active_set(state)
    return frozendict(
        {
            uid: target_view(
                retired=row.retired,
                inject=row.inject.keys(),
                realms=_ONE_REALM,
                store=store,
                active=active,
            )
            for uid, row in state.fibers.items()
        }
    )


def _length(apply: object, /) -> int:
    """`len(e_n)` — the iterations a program holds, the unit iterator counting as none."""
    return len(apply) if isinstance(apply, tuple) else 0


def states(trace: Trace, /) -> tuple[State, ...]:
    """The induced `γ^t` sequence; `applicable` is asserted at each.

    One state longer than the trace has steps: `states(trace)[t]` is "the state the first `t` of
    them reach" (Definition 58), so `[0]` is `trace.initial` and `[-1]` the endpoint.
    """
    reached = [trace.initial]
    for index, step in enumerate(trace.steps):
        state = reached[-1]
        if not applicable(state, step):
            raise Violation(
                claim="Definition 58",
                citation="paper.txt:1995",
                detail=(
                    f"step {index}, {step.rule} at fiber {step.uid}, has no premise satisfied at "
                    f"the state the first {index} steps reach, so the sequence is no history of "
                    "the relation and has no induced states — build it from the steps "
                    "`calculus.enabled` offers at each state, or ask for the part that is a "
                    "history with `replay(window=(…))`"
                ),
            )
        reached.append(apply_step(state, step))
    return tuple(reached)


def episodes(trace: Trace, uid: Uid, /) -> tuple[Episode, ...]:
    """One fiber's episodes, in order.

    A maximal run of states throughout which `installed_n` holds (Definition 58), reported at
    the step indices of the L-Begin that opens it and the L-Unload that closes it — which
    Lemma 59(4) makes the only two rules that can. A run still open at the endpoint has
    `end is None`; a run already open at `trace.initial` is not an episode of this trace at all
    (Definition 58 requires `¬installed^{b-1}`) and is not reported.
    """
    reached = _run(trace.initial, trace.steps)
    live = tuple(_installed(state, uid) for state in reached)
    found: list[Episode] = []
    opened: int | None = None
    for index, installed in enumerate(live):
        if installed and opened is None:
            opened = index
        elif not installed and opened is not None:
            if opened > 0:
                found.append(Episode(uid=uid, begin=opened - 1, end=index - 1))
            opened = None
    if opened is not None and opened > 0:
        found.append(Episode(uid=uid, begin=opened - 1, end=None))
    return tuple(found)


def replay(
    trace: Trace, /, *, skip: AbstractSet[Uid] = frozenset(), window: tuple[int, int] | None = None
) -> State:
    """Re-apply the steps, **omitting those that act on a skipped fiber**.

    Theorem 68's counterfactual exactly, and Corollary 69's too. Raises `Violation` if a
    retained step is not `applicable` in the replayed state, which is itself the content of
    Lemma 60.

    `window` is a half-open range of **step** indices: the replay is seeded with the state the
    first `window[0]` steps of the *whole* trace reach — `γ^b` of eq. 55, at
    `window = (episode.begin + 1, episode.end)` — and applies the steps of
    `trace.steps[window[0]:window[1]]`. The prefix is applied unchecked, being the trace's own
    history and not a retained step of this replay.

    Omission is by `step.uid` alone, as "the acting fiber is not `n`" reads. Theorem 68's own
    hypothesis covers the rest: its right side is read "as the state reached had `n` never
    begun" only where no fiber `n` instantiates takes a step in the window, since such a fiber
    "is one that would not be there to take it" (paper line 2362).
    """
    start, stop = (0, len(trace.steps)) if window is None else window
    if not 0 <= start <= stop <= len(trace.steps):
        raise ValueError(
            f"a replay window must be a half-open range of step indices inside the trace: "
            f"{(start, stop)} is not, the trace holding {len(trace.steps)} steps — pass "
            "`(episode.begin + 1, episode.end)` for Theorem 68's `[b, u)`, or no window at all"
        )
    state = _run(trace.initial, trace.steps[:start])[-1]
    for index in range(start, stop):
        step = trace.steps[index]
        if step.uid in skip:
            continue
        if not applicable(state, step):
            raise Violation(
                claim="Lemma 60",
                citation="paper.txt:2122",
                detail=(
                    f"step {index}, {step.rule} at fiber {step.uid}, lost a premise in the replay "
                    f"that omits {sorted(skip)}: it is not applicable at the state the retained "
                    "steps reach, so the counterfactual is not a history"
                ),
            )
        state = apply_step(state, step)
    return state


def _operations(row: Row, /) -> dict[Key[Any, Any], bool]:
    """Each key this fiber's program operates at, and whether all it does there is by an `op`."""
    found: dict[Key[Any, Any], bool] = {}
    for token in row.apply if isinstance(row.apply, tuple) else ():
        if isinstance(token, Stage) and token.kind == "operate" and token.key is not None:
            found[token.key] = found.get(token.key, True) and token.op is not None
    return found


def _dependent_key(one: Row, other: Row, /) -> Key[Any, Any] | None:
    """A key at which operations of both programs occur and are not known to commute."""
    theirs = _operations(other)
    for key, invertible in _operations(one).items():
        if key in theirs and not (key.commutative and invertible and theirs[key]):
            return key
    return None


def transpose(trace: Trace, index: int, /) -> Trace | Violation:
    """Lemma 78: swap `step^t` and `step^{t+1}` when they act on different fibers and are
    independent, refusing with the clause that blocks it otherwise.

    The lemma's two clauses, as printed (paper lines 2721-2727): (1) both steps apply an
    *activation* rule — L-Begin, L-Iter or L-Finish, and none of the other three — at distinct
    fibers; (2) `step^t` applies an activation rule and `step^{t+1}` an orchestration rule, and
    `step^t` does not instantiate the fiber `step^{t+1}` acts on. Clause (2) is directional: an
    orchestration step followed by an activation step is not a case of the lemma, which is why
    `canonicalise` moves orchestration steps earlier and never later.

    Both clauses also ask that `F^t` be well formed and that `step^{t+1}` be applicable at
    `γ^t`, and both are checked here, together with the hypothesis Definition 58 carries into
    the lemma without restating it: `step^t` is a step *of a history*, applicable at `γ^t`.
    Without that one there is no second order to compare the first with, and a swap would be a
    rearrangement of a sequence the rules never offered. Clause (1)'s independence is checked at
    the one place it can fail, a key at which both fibers' programs operate (Definition 65):
    the key must carry the commutativity witness of Definition 46 and every such stage an `op`,
    a constant write commuting with no other. Lemma 66 takes every key as witnessed; the port's
    keys are not unless their author says so, and the witness is taken as given, since nothing
    can verify it (one of the three standing author obligations in `README.md`).
    """
    if not 0 <= index < len(trace.steps) - 1:
        return Violation(
            claim="Lemma 78",
            citation="paper.txt:2721",
            detail=(
                f"there is no pair at index {index}: the lemma is stated at steps `t` and `t + 1` "
                f"of a trace, and this one holds {len(trace.steps)} steps"
            ),
        )
    first, second = trace.steps[index], trace.steps[index + 1]
    if first.uid == second.uid:
        return Violation(
            claim="Lemma 78",
            citation="paper.txt:2721",
            detail=(
                f"both steps act on fiber {first.uid}; the lemma is stated at distinct fibers `m` "
                "and `n`, and a fiber's own steps have nothing to exchange"
            ),
        )
    if first.rule in _ACTIVATION and second.rule in _ACTIVATION:
        clause = "Lemma 78(1)"
    elif first.rule in _ACTIVATION and second.rule in _ORCHESTRATION:
        clause = "Lemma 78(2)"
    else:
        return Violation(
            claim="Lemma 78",
            citation="paper.txt:2721",
            detail=(
                f"{first.rule} then {second.rule} is neither clause (1), two activation rules "
                "(L-Begin, L-Iter, L-Finish), nor clause (2), an activation rule followed by an "
                "orchestration rule (O-Insert, O-Retire, O-Remove); L-Divert, L-Leave and "
                "L-Unload are activation rules in neither clause, and clause (2) is directional"
            ),
        )
    state = _run(trace.initial, trace.steps[:index])[-1]
    if not well_formed(state):
        return Violation(
            claim=clause,
            citation="paper.txt:2721",
            detail=(
                f"the registry at index {index} is not well formed, which is the lemma's "
                "hypothesis (Definition 63); Theorem 64 says a history of the rules cannot reach "
                "such a state, so the trace is not one"
            ),
        )
    if not applicable(state, first):
        return Violation(
            claim=clause,
            citation="paper.txt:1995",
            detail=(
                f"step {index}, {first.rule} at fiber {first.uid}, has no premise at the state "
                f"the first {index} steps reach: the lemma is stated at two steps of a history "
                "(Definition 58), and a sequence whose step the rules never offered has no "
                "second order to compare the first with — check the trace with `states()`"
            ),
        )
    if clause == "Lemma 78(2)" and second.uid in _instantiated(state, first):
        return Violation(
            claim="Lemma 78(2)",
            citation="paper.txt:2750",
            detail=(
                f"step {index} instantiates fiber {second.uid}, which step {index + 1} acts on: "
                "the clause excepts that case, 'step `t` not instantiating `n` is what keeps `n` "
                f"present at `γ^t` where O-Retire and O-Remove require it' — a {second.rule} of "
                "a fiber nothing has drawn yet has no fiber to act on"
            ),
        )
    if not applicable(state, second):
        return Violation(
            claim=clause,
            citation="paper.txt:2724",
            detail=(
                f"step {index + 1}, {second.rule} at fiber {second.uid}, is not applicable at "
                f"`γ^{index}`, which both clauses require of the step that moves earlier"
            ),
        )
    if clause == "Lemma 78(1)":
        shared = _dependent_key(state.fibers[first.uid], state.fibers[second.uid])
        if shared is not None:
            return Violation(
                claim=clause,
                citation="paper.txt:2260",
                detail=(
                    f"fibers {first.uid} and {second.uid} both operate at the key {shared.name!r} and "
                    "the two are not independent (Definition 65): that takes a key declaring "
                    "`commutative` (Definition 46) and, on both sides, operations with an "
                    "`op`, a constant write commuting with no other"
                ),
            )
    swapped = (*trace.steps[:index], second, first, *trace.steps[index + 2 :])
    return Trace(initial=trace.initial, steps=swapped)


def delete_episode(trace: Trace, episode: Episode, /) -> Trace:
    """Lemma 79: drop every step acting on `uid` within `[begin, end]`.

    The lemma deletes two sets of steps, and both are dropped here (paper lines 2756-2758):
    the episode's own steps — those acting on `uid` within `[begin, end]` — **and** every step
    of the trace acting on a name of `R`, the names the episode's instantiations drew. The
    second set is Lemma 62(2)'s business and not an extra: "an O-Retire or O-Remove of an absent
    name having no fiber to act on" is why such a step "has to be deleted rather than kept", and
    a trace that kept one would not be a history of the rules.

    An **orchestration** step acting on `uid` inside the span is not one of the episode's steps
    and survives. The lemma's proof turns on it: "the deleted steps of `n` edit no field but
    `θ_n`", which is false of the O-Retire that typically turns `target_n` and so closes the
    episode in the first place, and Theorem 80(1) goes on to move that very step to the front.
    Deleting it would also falsify the lemma's own conclusion, which is `≃`-equality outside
    `R` — and `≃` compares `τ`.

    Raises `Violation` for an open episode: the lemma is stated at an episode that closes, and
    an open one has no `γ^{u+1}` for the state the surviving steps reach to be compared with.
    """
    if episode.end is None:
        raise Violation(
            claim="Lemma 79",
            citation="paper.txt:2753",
            detail=(
                f"the episode of fiber {episode.uid} opened at step {episode.begin} never closes, "
                "and the lemma is stated at an episode that does: deleting an open one leaves the "
                "fiber's installed effects in the state with no accumulator run to withdraw them "
                "— unload the fiber first, or pass a closed episode `episodes()` reports"
            ),
        )
    if not 0 <= episode.begin <= episode.end < len(trace.steps):
        raise ValueError(
            f"an episode must span step indices of the trace: [{episode.begin}, {episode.end}] "
            f"does not, the trace holding {len(trace.steps)} steps — pass an `Episode` that "
            "`episodes(trace, uid)` reported for this trace"
        )
    reached = _run(trace.initial, trace.steps)
    dropped = frozenset(
        index
        for index in range(episode.begin, episode.end + 1)
        if trace.steps[index].uid == episode.uid and trace.steps[index].rule in _EPISODIC
    )
    drawn: frozenset[Uid] = frozenset()
    for index in sorted(dropped):
        drawn |= _instantiated(reached[index], trace.steps[index])
    kept = tuple(
        step for index, step in enumerate(trace.steps) if index not in dropped and step.uid not in drawn
    )
    return Trace(initial=trace.initial, steps=kept)


def _ranks(trace: Trace, /) -> tuple[tuple[int, int], ...]:
    """Theorem 80(1)'s shape as a sort key, one per step of the trace as it stands.

    `(0, 0)` for an orchestration step, which the canonical form puts before every lifecycle
    step; `(1, j)` for a lifecycle step, where `j` orders the fibers by the first lifecycle step
    each takes, so a fiber's episodes end up contiguous and in the order the trace itself
    linearized them — which is a linearization of `⊲`, the trace being a history.

    Two steps of equal rank are never exchanged, so the relative order of the orchestration
    steps and of a fiber's own steps is preserved, as clause (1) requires ("Moving each to the
    front in turn preserves their relative order").
    """
    order: dict[Uid, int] = {}
    for step in trace.steps:
        if step.rule not in _ORCHESTRATION and step.uid not in order:
            order[step.uid] = len(order)
    return tuple((0, 0) if step.rule in _ORCHESTRATION else (1, order[step.uid]) for step in trace.steps)


def canonicalise(trace: Trace, /) -> Trace:
    """Theorem 80(1)'s canonical form, by repeated `transpose` to a fixpoint.

    The ranks of `_ranks` are computed **once**, from the trace as given, and carried with the
    steps as they move; a swap is taken only where it strictly lowers the rank pair and
    `transpose` accepts it, so each swap removes exactly one inversion against a fixed key and
    the loop terminates.

    The fixpoint is Theorem 80(1)'s form for a trace whose episodes are all open, which is what
    the theorem's own argument reduces to once Lemma 79 has removed the closing ones. A trace
    still holding a closing episode reaches a fixpoint short of that form, because L-Divert,
    L-Leave and L-Unload are activation rules in neither clause of Lemma 78 and so cannot be
    exchanged with anything: that is the reach of the lemma, not a failure of this function.
    Either way the endpoint is preserved up to `calculus.state_equiv`, which is what Theorem
    80(2) is stated at.
    """
    ranked = list(_ranks(trace))
    current = trace
    moved = True
    while moved:
        moved = False
        for index in range(len(ranked) - 1):
            if ranked[index] <= ranked[index + 1]:
                continue
            swapped = transpose(current, index)
            if isinstance(swapped, Violation):
                continue
            current = swapped
            ranked[index], ranked[index + 1] = ranked[index + 1], ranked[index]
            moved = True
    return current


def bound(trace: Trace, /) -> frozendict[Uid, int]:
    """Theorem 73(2)'s `S(n) ≤ (K+3)(V(n)+1)` per fiber.

    A computed budget the random-history suite fails against rather than hanging.

    `K` is `max len(e_n)` over every row the trace ever holds, as the theorem's hypothesis
    `len(e_n) ≤ K` reads it, and `V(n)` is eq. 60's `|{t : target_n^t ≠ target_n^{t+1}}|`,
    counted over the induced states with `target_n` read as `⊥` wherever the registry does not
    hold `n`. That reading counts the entry of a fiber whose target is immediately resolved as a
    turn, which errs the budget **upward**: the theorem assumes "every step apply a lifecycle
    rule", so a trace holding orchestration steps is outside its hypotheses, and a budget too
    large is weak where one too small fails a sound suite.

    The keys are the names the trace ever holds — Definition 65's `N`, the set the theorem
    assumes finite.
    """
    reached = _run(trace.initial, trace.steps)
    seen = [_targets(state) for state in reached]
    names = frozenset(uid for state in reached for uid in state.fibers)
    width = max((_length(row.apply) for state in reached for row in state.fibers.values()), default=0)
    return frozendict(
        {
            uid: (width + 3)
            * (
                1
                + sum(
                    1
                    for before, after in zip(seen[:-1], seen[1:], strict=True)
                    if before.get(uid, NoTarget) != after.get(uid, NoTarget)
                )
            )
            for uid in names
        }
    )


def writes(before: State, after: State, /) -> frozenset[Cell]:
    """One step's write inventory, as data.

    Every cell of every fiber **present at both ends** whose value moved, which is the scope
    Lemma 59 is stated at ("all fibers `m, n` present at `γ^t`"). A fiber that the step added or
    took away contributes none: that write is `dom(F_γ)`, Table 1's fifth column at O-Insert and
    O-Remove, and `CellKind` names no cell for it — so `table1` can say that those two rules
    write nothing on a fiber already there, which is a claim with content.

    A cell counts as written where its value *moved*: a rule that assigns a field the value it
    already held writes nothing observable, and Lemma 59 is an accounting of what moves. Values
    are compared with `==` and never through a key's `≃_k`, which is the conservative direction
    here — a table whose binding changed only up to `≃_k` is still reported, so the subset check
    against `table1` stays strict where the equivalences of §4.3 would relax it.
    """
    found: set[Cell] = set()
    for uid, row in before.fibers.items():
        later = after.fibers.get(uid)
        if later is None:
            continue
        columns, moved = _cells(row), _cells(later)
        found.update(Cell(uid=uid, kind=kind) for kind, value in columns.items() if value != moved[kind])
    return frozenset(found)


def table1(rule: Rule, /) -> frozenset[CellKind]:
    """**Table 1 as data.**

    Lemma 59 (paper lines 2070-2092) then becomes one mechanical check —
    `writes(γ^t, γ^{t+1}) ⊆ table1(step^t.rule)` after every step — instead of six
    hand-written assertions, and a rule that grows a write is caught by the table rather than
    by a reviewer.

    Defined on `calculus.NINE` alone. §4.4's `L-Divert-Fail` is a `Rule` and an ordinary `Step`
    — `replay`, `transpose` and `delete_episode` treat it like any other — but it is held
    outside `NINE` precisely because Lemma 59 and Theorem 64 are stated over the nine proper, so
    asking for its row raises rather than inventing one.
    """
    row = _TABLE1.get(rule)
    if row is None:
        raise ValueError(
            f"Table 1 has one row per rule of `calculus.NINE`, and {rule!r} is not one of them: "
            "§4.4's tenth rule is held outside `NINE` because Lemma 59 and Theorem 64 are stated "
            "over the nine proper — filter a trace's steps on `calculus.NINE` before looking up "
            "a row, as the invariants suite does"
        )
    return row
