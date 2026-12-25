"""§1.8b: `episodes`, `replay(skip=)` as Theorem 68's counterfactual, `transpose` (Lemma 78),
`delete_episode` (Lemma 79), `canonicalise` (Theorem 80(1)), `bound` (Theorem 73(2)) and
`writes` checked against `table1` (Lemma 59 as one mechanical check).

Every trace below is a **history**: a sequence whose every step is `applicable` at the state it
is taken at, built out of `calculus`'s own public surface and asserted to be one by `states`,
which refuses a sequence that is not. That is what makes the trace-level results testable at
all — a property stated over `γ^b … γ^u` says nothing about a sequence of steps the rules never
offered.

Comparisons are read at the equivalence the paper states each result at: `store_equiv` for the
`≃_K` of Theorem 68 and Corollary 69, `state_equiv` for the `≃` of Lemma 78 and Theorem 80(2),
and both through `EQ`, a per-key `≃_k` — never `==`, which paper lines 2416-2419 reject
outright.
"""

import contextlib
import dataclasses
from collections.abc import Iterator
from typing import Any, get_args

import pytest
from libs.cordis.tests.conftest import CACHE, COUNTER, DB, IDS, PORT

from cordis import FiberState, Impl, Key, KeyEq
from cordis.calculus import (
    NINE,
    EqLookup,
    Invertible,
    Root,
    Row,
    Rule,
    Spec,
    Stage,
    State,
    Step,
    state_equiv,
    state_map,
    store_equiv,
)
from cordis.decisions import digest
from cordis.trace import (
    Cell,
    CellKind,
    Episode,
    Trace,
    Violation,
    bound,
    canonicalise,
    delete_episode,
    episodes,
    replay,
    states,
    table1,
    transpose,
    writes,
)

# --- building traces ------------------------------------------------------------------------
# A trace is a seed and its steps, and the seed every history below starts from is the paper's
# own `γ^0`: "the sequence starts at a γ^0 with dom(F^0) = ⌀, so every fiber comes into
# existence by an O-Insert" (paper line 1999). So a scenario is written as its steps alone.


def _key_eq(key: Key[Any, Any], /) -> KeyEq[Any]:
    """The key's own `≃_k`, and `==` for a key declaring none."""
    return key.eq if key.eq is not None else (lambda left, right: bool(left == right))


EQ: EqLookup = _key_eq
"""The per-key `≃_k` every comparison below is read at (§1.8, paper lines 2416-2419)."""


def _seed() -> State:
    """`γ^0`: the empty registry, with the first name free."""
    return State(fibers=frozendict(), next_uid=1)


def _trace(*steps: Step) -> Trace:
    """A history over `γ^0`."""
    return Trace(initial=_seed(), steps=steps)


def _row(
    *,
    inject: tuple[Key[Any, Any], ...] = (),
    provide: tuple[Key[Any, Any], ...] = (),
    state: FiberState = FiberState.INACTIVE,
    committed: frozendict[Key[Any, Any], Impl[Any]] | None = None,
) -> Row:
    """One registry row at Definition 49's fresh values, for the one trace that needs a seed."""
    return Row(
        inject=frozendict({key: None for key in inject}),
        provide=frozenset(provide),
        apply=(),
        parent=Root,
        table=frozendict(),
        retired=False,
        state=state,
        remaining=(),
        accumulator=(),
        committed=committed,
    )


_PROVIDES_DB = Spec(provide=frozenset({DB}), apply=(Stage("provide", key=DB, value="db"),))
"""A component providing `DB`: one provision stage, so `len(e_n) = 1`."""

_OPERATES_ON_DB = Spec(
    inject=frozendict({DB: None}),
    apply=(Stage("operate", key=DB, value="db!", restore="db"),),
)
"""A consumer of `DB` whose one iteration operates on it, carrying its own inverse's payload."""

_PROVIDES_CACHE = Spec(provide=frozenset({CACHE}), apply=(Stage("provide", key=CACHE, value="cache"),))
_PROVIDES_PORT = Spec(provide=frozenset({PORT}), apply=(Stage("provide", key=PORT, value=8080),))
_NEEDS_CACHE = Spec(inject=frozendict({CACHE: None}))
_NEEDS_DB = Spec(inject=frozendict({DB: None}))

_PROVIDES_COUNTER = Spec(provide=frozenset({COUNTER}), apply=(Stage("provide", key=COUNTER, value=0),))
_ALLOCATES = Spec(
    inject=frozendict({COUNTER: None}),
    apply=(Stage("operate", key=COUNTER, value=1, restore=2),),
)
"""A monotone allocator at `COUNTER`: its inverse writes 2, not the 0 the iteration found.

Paper lines 2416-2419 — "a monotone allocator is not rewound" — and `COUNTER`'s own `≃_k`
forgets the value, which is what makes `≃_K` and `==` disagree about this fiber's recovery."""
_INSTANTIATES = Spec(apply=(Stage("instantiate", spec=Spec(provide=frozenset({PORT})), uid=2),))
"""A component whose one iteration takes Definition 52's primitive, drawing the name 2."""

_PROVIDES_TWO = Spec(
    provide=frozenset({DB, CACHE}),
    apply=(Stage("provide", key=DB, value="db"), Stage("provide", key=CACHE, value="cache")),
)
"""Two provisions, so `len(e_n) = 2` and the fiber's reload takes an **L-Iter** before its
L-Finish: `applicable` routes a forward step to L-Iter at `len(remaining) > 1` and to L-Finish
at one or none, so a one-stage program never reaches the L-Iter row of Table 1 at all."""

_OPERATES_TWICE_ON_DB = Spec(
    inject=frozendict({DB: None}),
    apply=(
        Stage("operate", key=DB, value="x", restore="db"),
        Stage("operate", key=DB, value="y", restore="x"),
    ),
)
"""A two-iteration consumer of `DB`, which is what leaves a fiber `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀` with an iteration
still in hand — the only state an **L-Divert** applies at."""


INTERLEAVED = _trace(
    Step("O-Insert", 1, insert=_PROVIDES_DB),  # 0
    Step("L-Begin", 1),  # 1   episode of 1 opens
    Step("L-Finish", 1),  # 2  DB installed, 1 ACTIVE
    Step("O-Insert", 2, insert=_OPERATES_ON_DB),  # 3
    Step("L-Begin", 2),  # 4   episode of 2 opens, committing to 1
    Step("O-Insert", 3, insert=_PROVIDES_CACHE),  # 5  a foreign step inside 2's episode
    Step("L-Begin", 3),  # 6                         another
    Step("L-Finish", 3),  # 7                        another, and one that writes a table
    Step("L-Finish", 2),  # 8   2's own iteration operates on DB
    Step("O-Retire", 2),  # 9   turns target_2 to ⊥
    Step("L-Leave", 2),  # 10
    Step("L-Unload", 2),  # 11  episode of 2 closes, its accumulator restoring DB
    Step("O-Retire", 1),  # 12
    Step("L-Leave", 1),  # 13
    Step("L-Unload", 1),  # 14  episode of 1 closes, its accumulator withdrawing DB
)
"""A provider, a consumer of it, and a third fiber taking three steps inside the consumer's
episode — so Theorem 68's index set `t_1 < ⋯ < t_l` is not empty and its counterfactual says
something. Both episodes close, which is what Theorem 70's bracketing and Lemma 79 need."""

INSTANTIATION = _trace(
    Step("O-Insert", 1, insert=_INSTANTIATES),  # 0
    Step("L-Begin", 1),  # 1
    Step("L-Finish", 1),  # 2   draws the name 2 (Definition 52)
    Step("O-Retire", 1),  # 3
    Step("L-Leave", 1),  # 4
    Step("L-Unload", 1),  # 5   the accumulator retires 2 — Table 1's note
    Step("O-Remove", 2),  # 6   a step acting on a name the episode drew: Lemma 79's `R`
)

FAILURE = _trace(
    Step("O-Insert", 1, insert=_PROVIDES_DB),  # 0
    Step("L-Begin", 1),  # 1
    Step("L-Divert-Fail", 1, error="boom"),  # 2  §4.4's tenth rule
    Step("L-Unload", 1),  # 3
)

CONCURRENT = _trace(
    Step("O-Insert", 1, insert=_PROVIDES_CACHE),  # 0
    Step("O-Insert", 2, insert=_PROVIDES_PORT),  # 1
    Step("L-Begin", 1),  # 2
    Step("L-Begin", 2),  # 3
    Step("L-Finish", 1),  # 4
    Step("L-Finish", 2),  # 5
)
"""Two fibers sharing no key, their activation steps interleaved — Lemma 78(1)'s shape, and
Theorem 80(1)'s subject once `canonicalise` has made each episode contiguous."""

MONOTONE = _trace(
    Step("O-Insert", 1, insert=_PROVIDES_COUNTER),  # 0
    Step("L-Begin", 1),  # 1
    Step("L-Finish", 1),  # 2  COUNTER provided at 0
    Step("O-Insert", 2, insert=_ALLOCATES),  # 3
    Step("L-Begin", 2),  # 4   episode of 2 opens
    Step("L-Finish", 2),  # 5  allocates, its inverse restoring 2 rather than the 0 it found
    Step("O-Retire", 2),  # 6
    Step("L-Leave", 2),  # 7
    Step("L-Unload", 2),  # 8  episode of 2 closes, the inverse writing 2
)
"""A fiber whose iteration **is not rewound**, so that the `≃_K` of Corollary 69 and `==` come
apart on one trace — which is the whole reason §1.8's comparisons take a per-key `≃_k`."""

ITERATED = _trace(
    Step("O-Insert", 1, insert=_PROVIDES_TWO),  # 0
    Step("L-Begin", 1),  # 1
    Step("L-Iter", 1),  # 2   DB provided, one iteration still in hand
    Step("L-Finish", 1),  # 3  CACHE provided
    Step("O-Retire", 1),  # 4
    Step("L-Leave", 1),  # 5
    Step("L-Unload", 1),  # 6  the accumulator withdraws both provisions
)
"""A two-iteration program, so the trace takes Table 1's **L-Iter** row — which no one-stage
component can reach, `applicable` routing a forward step there only at `len(remaining) > 1`."""


def _diverted(*, landing: bool) -> Trace:
    """A consumer diverted mid-reload: its provider is retired under it while it still holds an
    iteration, so `target_2 ≠ ω_2` at a `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀` fiber and L-Divert applies.

    `landing` picks the rule's alternative (paper line 1870): landing gives `Ψ^t = pr₁ ∘ i`,
    aborting gives `idΓ`, which is the one place Table 1's fourth column branches inside a row.
    """
    return _trace(
        Step("O-Insert", 1, insert=_PROVIDES_DB),  # 0
        Step("L-Begin", 1),  # 1
        Step("L-Finish", 1),  # 2
        Step("O-Insert", 2, insert=_OPERATES_TWICE_ON_DB),  # 3
        Step("L-Begin", 2),  # 4   episode of 2 opens, committing to 1
        Step("L-Iter", 2),  # 5   the first operation lands
        Step("O-Retire", 2),  # 6  turns target_2 away from ω_2 mid-reload
        Step("L-Divert", 2, landing=landing),  # 7
        Step("L-Unload", 2),  # 8  the accumulator restores what landed
        Step("O-Retire", 1),  # 9
        Step("L-Leave", 1),  # 10
        Step("L-Unload", 1),  # 11
    )


DIVERTED = _diverted(landing=True)
ABORTED = _diverted(landing=False)

_SWEPT: tuple[Trace, ...] = (
    INTERLEAVED,
    INSTANTIATION,
    FAILURE,
    CONCURRENT,
    MONOTONE,
    ITERATED,
    DIVERTED,
    ABORTED,
)
"""The traces Lemma 59 is checked over, which between them take every rule of `NINE`.

`test_the_sweep_takes_every_rule_of_the_nine` is what keeps that true: a rule no trace takes is
a row of `table1` the mechanical check asserts nothing whatever about."""

_IDENTITY_PSI: tuple[Rule, ...] = ("O-Insert", "O-Retire", "O-Remove", "L-Begin", "L-Leave")
"""The rules Table 1 gives `Ψ^t = idΓ`, whose every write is at the fiber the step acts on."""

_EPISODIC: tuple[Rule, ...] = ("L-Begin", "L-Iter", "L-Finish", "L-Divert", "L-Leave", "L-Unload")
"""The lifecycle rules, which are the steps Theorem 73's `S(n)` counts."""


# --- Violation ------------------------------------------------------------------------------


def test_violation_names_its_clause_where_a_reader_sees_it() -> None:
    """A `Violation` reaches its `except` carrying the paper clause it failed, and renders it.

    Two things a `@dataclass(frozen=True, slots=True) class Violation(Exception)` gets wrong,
    which is why this module's is not frozen and defines `__str__`:

    - `contextlib._GeneratorContextManagerBase.__exit__` assigns `__traceback__` from Python,
      which a frozen dataclass's `__setattr__` refuses — so a `Violation` raised inside any
      `@contextlib.contextmanager` body (a fixture, a `with` in a test, a report writer) is
      lost and a `FrozenInstanceError` naming no clause arrives in its place.
    - a dataclass never calls `Exception.__init__`, so `args` is empty and the default
      rendering of an escaping `Violation` is the bare word `cordis.trace.Violation` —
      "a report names 'Lemma 59(5), paper.txt:2088'" only if the three fields are in `str`.
    """

    @contextlib.contextmanager
    def around() -> Iterator[None]:
        yield

    with pytest.raises(Violation) as raised, around():
        states(_trace(Step("L-Begin", 1)))

    failed = raised.value
    assert (failed.claim, failed.citation) == ("Definition 58", "paper.txt:1995")
    assert str(failed) == f"Definition 58 (paper.txt:1995): {failed.detail}"
    assert failed == Violation(claim=failed.claim, citation=failed.citation, detail=failed.detail)


# --- states ---------------------------------------------------------------------------------


def test_states_are_the_induced_sequence() -> None:
    """`states(trace)[t]` is "the state the first `t` steps reach" (Definition 58)."""
    reached = states(INTERLEAVED)
    assert len(reached) == len(INTERLEAVED.steps) + 1
    assert reached[0] == INTERLEAVED.initial
    assert reached[3].fibers[1].state is FiberState.ACTIVE
    assert reached[-1].fibers[1].state is FiberState.INACTIVE


def test_states_refuses_a_sequence_that_is_no_history() -> None:
    """A step whose premises fail is not a step of the relation, so there are no states."""
    with pytest.raises(Violation) as raised:
        states(_trace(Step("L-Begin", 1)))
    assert raised.value.claim == "Definition 58"
    assert "L-Begin" in raised.value.detail


# --- episodes -------------------------------------------------------------------------------


def test_episodes_are_the_spans_installed_holds_over() -> None:
    """One `Episode` per maximal run of `installed_n`, at the step indices that bracket it."""
    assert episodes(INTERLEAVED, 1) == (Episode(uid=1, begin=1, end=14),)
    assert episodes(INTERLEAVED, 2) == (Episode(uid=2, begin=4, end=11),)
    assert episodes(INTERLEAVED, 3) == (Episode(uid=3, begin=6, end=None),)
    reached = states(INTERLEAVED)
    opened = episodes(INTERLEAVED, 2)[0]
    assert INTERLEAVED.steps[opened.begin].rule == "L-Begin"
    assert INTERLEAVED.steps[opened.end or 0].rule == "L-Unload"
    assert reached[opened.begin].fibers[2].state is FiberState.INACTIVE
    assert all(
        reached[index].fibers[2].state is not FiberState.INACTIVE
        for index in range(opened.begin + 1, (opened.end or 0) + 1)
    )


def test_episodes_strictly_bracket_a_dependent() -> None:
    """Theorem 70(2): `b < b′` and `u′ < u`, the consumer's episode inside the provider's."""
    provider = episodes(INTERLEAVED, 1)[0]
    consumer = episodes(INTERLEAVED, 2)[0]
    committed = states(INTERLEAVED)[consumer.begin + 1].fibers[2].committed
    assert committed is not None
    assert digest(committed) == frozendict({DB: 1})
    assert provider.begin < consumer.begin
    assert consumer.end is not None and provider.end is not None
    assert consumer.end < provider.end


def test_episodes_separates_two_episodes_of_one_fiber() -> None:
    """A fiber reloaded against a new provider has two episodes, and Lemma 59(2) holds in each.

    "`ω_n` comes into existence only where `step^t = L-Begin(n)` and ceases only where
    `step^t = L-Unload(n)`, so `ω_n^t` is constant for `t` in an episode of `n`" — here the
    first episode's view names fiber 1 throughout and the second's names fiber 3, the provider
    the registry held by then.
    """
    reloaded = _trace(
        Step("O-Insert", 1, insert=_PROVIDES_DB),  # 0
        Step("L-Begin", 1),  # 1
        Step("L-Finish", 1),  # 2
        Step("O-Insert", 2, insert=_NEEDS_DB),  # 3
        Step("L-Begin", 2),  # 4   first episode of 2 opens, committing to 1
        Step("L-Finish", 2),  # 5  the unit iteration lands
        Step("O-Retire", 1),  # 6
        Step("L-Leave", 1),  # 7   DB leaves σ_γ, turning target_2 to ⊥
        Step("L-Leave", 2),  # 8
        Step("L-Unload", 2),  # 9  first episode of 2 closes
        Step("L-Unload", 1),  # 10 DB withdrawn
        Step("O-Remove", 1),  # 11 freeing the provision for a fresh claim
        Step("O-Insert", 3, insert=_PROVIDES_DB),  # 12
        Step("L-Begin", 3),  # 13
        Step("L-Finish", 3),  # 14 DB provided again, by another fiber
        Step("L-Begin", 2),  # 15 second episode of 2 opens, committing to 3
    )
    reached = states(reloaded)
    first, second = episodes(reloaded, 2)
    assert (first, second) == (Episode(uid=2, begin=4, end=9), Episode(uid=2, begin=15, end=None))

    def view(index: int, /) -> object:
        committed = reached[index].fibers[2].committed
        return None if committed is None else digest(committed)

    assert {view(index) for index in range(first.begin + 1, (first.end or 0) + 1)} == {frozendict({DB: 1})}
    assert view(first.begin) is None
    assert view((first.end or 0) + 1) is None
    assert view(second.begin + 1) == frozendict({DB: 3})


def test_episodes_ignores_a_span_the_trace_did_not_open() -> None:
    """Definition 58 requires `b > 0` and `¬installed^{b-1}`, so a seeded span is no episode."""
    live = _row(state=FiberState.ACTIVE, committed=frozendict())
    seeded = Trace(
        initial=State(fibers=frozendict({1: live}), next_uid=2),
        steps=(Step("O-Retire", 1), Step("L-Leave", 1), Step("L-Unload", 1)),
    )
    assert states(seeded)[-1].fibers[1].state is FiberState.INACTIVE
    assert episodes(seeded, 1) == ()


# --- replay ---------------------------------------------------------------------------------


def test_replay_reproduces_a_trace_it_skips_nothing_of() -> None:
    """With no `skip` and no `window`, a replay of a history is that history's endpoint."""
    assert replay(INTERLEAVED) == states(INTERLEAVED)[-1]
    assert replay(INTERLEAVED, window=(0, 3)) == states(INTERLEAVED)[3]
    assert replay(INTERLEAVED, window=(5, 8)) == states(INTERLEAVED)[8]


def test_replay_is_theorem_68s_counterfactual() -> None:
    """eq. 55: `g_n^u(γ^u) ≃_K (Ψ^{t_l} ∘ ⋯ ∘ Ψ^{t_1})(γ^b)`.

    `u = 9` lies in the episode of fiber 2, whose accumulator by then carries the inverse of the
    operation its one iteration performed on `DB`. The right side is the same window replayed
    with fiber 2's own steps omitted — steps 5, 6 and 7 of the trace, the three the third fiber
    takes inside the episode. The two agree on every table and differ on the control fields,
    which is exactly the reach eq. 55 claims.
    """
    episode = episodes(INTERLEAVED, 2)[0]
    assert episode.end is not None
    accumulated = states(INTERLEAVED)[9]
    assert accumulated.fibers[2].accumulator == (Stage("operate", key=DB, value="db", restore="db!"),)

    recovered = state_map(accumulated, Step("L-Unload", 2))
    counterfactual = replay(INTERLEAVED, skip={2}, window=(episode.begin + 1, 9))

    assert store_equiv(recovered, counterfactual, EQ)
    assert not state_equiv(recovered, counterfactual, EQ)
    assert counterfactual.fibers[2].state is FiberState.LOADING
    assert recovered.fibers[2].state is FiberState.ACTIVE


def test_terminal_recovery_leaves_the_fibers_table_empty() -> None:
    """Corollary 69: `γ^{u+1} ≃_K` the counterfactual, "in particular `σ_n^{u+1} = ⌀`".

    Read at the consumer, whose episode closes at step 11. The provider's own episode is the
    case the corollary cannot be read at *through `replay`*: deleting fiber 1's steps takes
    `DB` out of `σ_γ` and fiber 2's L-Begin loses a premise, so the counterfactual is no
    history — which `test_replay_holds_every_retained_step_to_its_premises` is. Eq. 56's right
    side is a composite of state maps and asks for no premise; `replay` is the stronger reading
    §1.8b fixes, so the pair of tests records where the two come apart.
    """
    episode = episodes(INTERLEAVED, 2)[0]
    assert episode.end is not None
    closed = states(INTERLEAVED)[episode.end + 1]
    counterfactual = replay(INTERLEAVED, skip={2}, window=(episode.begin + 1, episode.end))
    assert store_equiv(closed, counterfactual, EQ)
    assert closed.fibers[2].table == frozendict()
    assert closed.fibers[2].state is FiberState.INACTIVE


def test_replay_holds_every_retained_step_to_its_premises() -> None:
    """Lemma 60's content: a retained step that lost a premise means the replay is no history."""
    with pytest.raises(Violation) as raised:
        replay(INTERLEAVED, skip={1})
    assert raised.value.claim == "Lemma 60"
    assert "L-Begin" in raised.value.detail


def test_recovery_is_read_at_each_keys_own_equivalence() -> None:
    """Corollary 69 holds at `≃_K` **through each key's `≃_k`**, and not at `==`.

    Paper lines 2416-2419: "each binding is restored only up to what its key's equivalence
    forgets, so a monotone allocator is not rewound". `MONOTONE`'s one iteration allocates at
    `COUNTER` and yields an inverse writing 2, while the counterfactual that never ran it
    leaves the 0 the provider installed. The corollary is true of this trace; the same
    comparison read with `==` is false, which is what makes `store_equiv`'s `EqLookup` a
    premise of every §4.3 property rather than a formality.
    """
    episode = episodes(MONOTONE, 2)[0]
    assert episode.end is not None
    closed = states(MONOTONE)[episode.end + 1]
    counterfactual = replay(MONOTONE, skip={2}, window=(episode.begin + 1, episode.end))

    def values(state: State, /) -> frozendict[str, Any]:
        return frozendict({impl.key.name: impl.value for impl in state.fibers[1].table.values()})

    assert values(closed) == frozendict({"counter": 2})
    assert values(counterfactual) == frozendict({"counter": 0})
    assert store_equiv(closed, counterfactual, EQ)
    assert not store_equiv(closed, counterfactual, lambda key: lambda left, right: left == right)


def test_replay_refuses_a_window_outside_the_trace() -> None:
    """A window is a half-open range of the trace's own step indices."""
    with pytest.raises(ValueError, match="window"):
        replay(INTERLEAVED, window=(2, len(INTERLEAVED.steps) + 1))


# --- transpose ------------------------------------------------------------------------------


def test_transpose_swaps_two_activation_steps() -> None:
    """Lemma 78(1): two activation rules at distinct fibers reach the same `γ^{t+2}`."""
    swapped = transpose(CONCURRENT, 2)
    assert isinstance(swapped, Trace)
    assert swapped.steps[2:4] == (Step("L-Begin", 2), Step("L-Begin", 1))
    assert state_equiv(states(CONCURRENT)[4], states(swapped)[4], EQ)
    assert state_equiv(states(CONCURRENT)[-1], states(swapped)[-1], EQ)


def test_transpose_moves_an_orchestration_step_earlier() -> None:
    """Lemma 78(2): an activation step followed by an orchestration rule at another fiber."""
    trace = _trace(
        Step("O-Insert", 1, insert=_PROVIDES_CACHE),
        Step("L-Begin", 1),
        Step("O-Insert", 2, insert=_PROVIDES_PORT),
        Step("L-Finish", 1),
    )
    swapped = transpose(trace, 1)
    assert isinstance(swapped, Trace)
    assert swapped.steps[1].rule == "O-Insert"
    assert state_equiv(states(trace)[-1], states(swapped)[-1], EQ)


def test_transpose_refuses_two_steps_of_one_fiber() -> None:
    """The lemma is stated at distinct fibers `m` and `n`."""
    refused = transpose(INTERLEAVED, 1)
    assert isinstance(refused, Violation)
    assert refused.claim == "Lemma 78"
    assert "fiber 1" in refused.detail


def test_transpose_refuses_a_pair_neither_clause_covers() -> None:
    """L-Divert, L-Leave and L-Unload are activation rules in neither clause."""
    refused = transpose(INTERLEAVED, 11)
    assert isinstance(refused, Violation)
    assert refused.claim == "Lemma 78"
    assert "L-Unload then O-Retire" in refused.detail


def test_transpose_is_directional_in_clause_two() -> None:
    """An orchestration step followed by an activation step is not a case of the lemma."""
    refused = transpose(CONCURRENT, 1)
    assert isinstance(refused, Violation)
    assert refused.claim == "Lemma 78"
    assert "O-Insert then L-Begin" in refused.detail


def test_transpose_refuses_to_cross_an_instantiation() -> None:
    """Clause (2)'s exception: "step `t` not instantiating `n` is what keeps `n` present"."""
    trace = _trace(
        Step("O-Insert", 1, insert=_INSTANTIATES),
        Step("L-Begin", 1),
        Step("L-Finish", 1),
        Step("O-Retire", 2),
    )
    assert states(trace)[-1].fibers[2].retired is True
    refused = transpose(trace, 2)
    assert isinstance(refused, Violation)
    assert refused.claim == "Lemma 78(2)"
    assert "instantiates fiber 2" in refused.detail


def test_transpose_refuses_where_the_later_step_has_no_premise_earlier() -> None:
    """Both clauses require `step^{t+1}` to be applicable at `γ^t`."""
    trace = _trace(
        Step("O-Insert", 1, insert=_PROVIDES_CACHE),
        Step("O-Insert", 2, insert=_NEEDS_CACHE),
        Step("L-Begin", 1),
        Step("L-Finish", 1),
        Step("L-Begin", 2),
    )
    assert states(trace)[-1].fibers[2].state is FiberState.LOADING
    refused = transpose(trace, 3)
    assert isinstance(refused, Violation)
    assert refused.claim == "Lemma 78(1)"
    assert "not applicable" in refused.detail


def test_transpose_refuses_an_index_that_is_no_pair() -> None:
    """The lemma is stated at steps `t` and `t + 1`, so the last index and any outside are not
    pairs — a refusal rather than an `IndexError`, `transpose` answering with a clause."""
    for index in (-1, len(CONCURRENT.steps) - 1, len(CONCURRENT.steps), 99):
        refused = transpose(CONCURRENT, index)
        assert isinstance(refused, Violation), index
        assert refused.claim == "Lemma 78"
        assert "no pair" in refused.detail


def test_transpose_refuses_a_pair_the_trace_never_took() -> None:
    """Definition 58 carries into the lemma the hypothesis it does not restate: `step^t` is a
    step of a history, taken at `γ^t`.

    Without it there is no second order to compare the first with, so a sequence whose earlier
    step the rules never offered is refused rather than silently rearranged. Here the L-Begin
    opens an episode of a fiber the registry does not hold.
    """
    broken = _trace(Step("L-Begin", 1), Step("O-Insert", 2, insert=_PROVIDES_PORT))
    with pytest.raises(Violation):
        states(broken)
    refused = transpose(broken, 0)
    assert isinstance(refused, Violation)
    assert refused.claim == "Lemma 78(2)"
    assert "step 0, L-Begin at fiber 1, has no premise" in refused.detail


def test_transpose_refuses_a_registry_that_is_not_well_formed() -> None:
    """ "Let `F^t` be well formed" is the lemma's first hypothesis (Definition 63).

    Theorem 64 says a history of the rules reaches no such state, so this trace is seeded with
    one: a fiber whose `π` names a name the registry does not hold, which is clause (1).
    """
    orphan = dataclasses.replace(_row(), parent=99)
    seeded = Trace(
        initial=State(fibers=frozendict({1: orphan, 2: _row()}), next_uid=3),
        steps=(Step("L-Begin", 1), Step("L-Begin", 2)),
    )
    refused = transpose(seeded, 0)
    assert isinstance(refused, Violation)
    assert refused.claim == "Lemma 78(1)"
    assert "not well formed" in refused.detail


def _operators(key: Key[Any, Any], start: object, first: Stage, second: Stage, /) -> Trace:
    """A provider of `key` and two consumers that each operate on it once, their L-Finish steps
    adjacent at indices 7 and 8."""
    consumes = frozendict({key: None})
    return _trace(
        Step(
            "O-Insert",
            1,
            insert=Spec(provide=frozenset({key}), apply=(Stage("provide", key=key, value=start),)),
        ),
        Step("L-Begin", 1),
        Step("L-Finish", 1),
        Step("O-Insert", 2, insert=Spec(inject=consumes, apply=(first,))),
        Step("O-Insert", 3, insert=Spec(inject=consumes, apply=(second,))),
        Step("L-Begin", 2),
        Step("L-Begin", 3),
        Step("L-Finish", 2),
        Step("L-Finish", 3),
    )


@pytest.mark.parametrize(
    "key",
    [DB, IDS],
    ids=["a key with no witness", "constant writes, which commute at no key"],
)
def test_transpose_refuses_operations_that_are_not_independent(key: Key[Any, Any]) -> None:
    """Lemma 78(1) takes `e_m` and `e_n` independent, and two fibers operating at one key are
    so only where its operations commute (Definition 65, Definition 46). Swapped all the same,
    the last write would differ."""
    trace = _operators(
        key,
        "start",
        Stage("operate", key=key, value="two", restore="start"),
        Stage("operate", key=key, value="three", restore="two"),
    )
    assert states(trace)[-1].fibers[1].table[key.own_realm].value == "three"
    for index in (5, 7):  # their L-Begins, which write nothing, are the same two effect functions
        refused = transpose(trace, index)
        assert isinstance(refused, Violation)
        assert refused.claim == "Lemma 78(1)"
        assert key.name in refused.detail and "Definition 65" in refused.detail


def test_transpose_swaps_operations_that_commute() -> None:
    """Definition 46's witness together with operations that are relative to the value they
    meet: both orders reach the same state."""

    def tag(entry: str, /) -> Stage:
        add = Invertible(
            forward=lambda held, one: held | {one},
            backward=lambda held, one: held - {one},
        )
        return Stage("operate", key=IDS, value=entry, op=add)

    trace = _operators(IDS, frozenset(), tag("two"), tag("three"))
    swapped = transpose(trace, 7)
    assert isinstance(swapped, Trace)
    assert state_equiv(states(trace)[-1], states(swapped)[-1], EQ)
    assert states(swapped)[-1].fibers[1].table[IDS.own_realm].value == frozenset({"two", "three"})


# --- canonicalise ---------------------------------------------------------------------------


def test_canonicalise_makes_each_episode_contiguous() -> None:
    """Theorem 80(1)'s form for a trace of open episodes: orchestration first, then one
    episode of each fiber in the order the trace linearized them."""
    canonical = canonicalise(CONCURRENT)
    assert canonical.steps == (
        Step("O-Insert", 1, insert=_PROVIDES_CACHE),
        Step("O-Insert", 2, insert=_PROVIDES_PORT),
        Step("L-Begin", 1),
        Step("L-Finish", 1),
        Step("L-Begin", 2),
        Step("L-Finish", 2),
    )
    assert len(states(canonical)) == len(states(CONCURRENT))
    assert state_equiv(states(CONCURRENT)[-1], states(canonical)[-1], EQ)
    assert canonicalise(canonical) == canonical


def test_canonicalise_puts_the_orchestration_steps_first() -> None:
    """ "Orchestration steps go next", each moved to the front past a lifecycle step."""
    trace = _trace(
        Step("O-Insert", 1, insert=_PROVIDES_CACHE),
        Step("L-Begin", 1),
        Step("O-Insert", 2, insert=_PROVIDES_PORT),
        Step("L-Finish", 1),
        Step("L-Begin", 2),
    )
    canonical = canonicalise(trace)
    assert [step.rule for step in canonical.steps] == [
        "O-Insert",
        "O-Insert",
        "L-Begin",
        "L-Finish",
        "L-Begin",
    ]
    assert state_equiv(states(trace)[-1], states(canonical)[-1], EQ)


def test_canonicalise_keeps_an_instantiated_fibers_orchestration_step_after_its_draw() -> None:
    """Theorem 80(1) divides the orchestration steps: those "at a fiber the orchestrator
    inserted preceding every lifecycle step and each of the rest following the step that
    instantiated the fiber it acts on".

    The second half is Lemma 78(2)'s exception doing the work. The O-Retire here acts on the
    name an L-Finish drew, so it moves earlier past the lifecycle step of an unrelated fiber
    and stops dead at the step that drew it — the O-Inserts passing it on their way to the
    front.
    """
    trace = _trace(
        Step("O-Insert", 1, insert=_INSTANTIATES),  # 0
        Step("L-Begin", 1),  # 1
        Step("L-Finish", 1),  # 2   draws the name 2
        Step("O-Insert", 3, insert=_PROVIDES_CACHE),  # 3
        Step("L-Begin", 3),  # 4
        Step("O-Retire", 2),  # 5   acts on the drawn name
    )
    canonical = canonicalise(trace)
    assert [(step.rule, step.uid) for step in canonical.steps] == [
        ("O-Insert", 1),
        ("O-Insert", 3),
        ("L-Begin", 1),
        ("L-Finish", 1),
        ("O-Retire", 2),
        ("L-Begin", 3),
    ]
    assert states(canonical)[-1].fibers[2].retired is True
    assert state_equiv(states(trace)[-1], states(canonical)[-1], EQ)
    assert canonicalise(canonical) == canonical


def test_canonicalise_reaches_a_fixpoint_on_a_closing_episode() -> None:
    """A trace holding L-Divert, L-Leave or L-Unload stalls where Lemma 78 stops, with its
    endpoint intact — the reach of the lemma, not a failure of the function.

    The fixpoint is pinned whole, because "it stalls" is what an identity `canonicalise` would
    also satisfy. Real work happens: the three O-Inserts reach the front and fiber 2's episode
    becomes contiguous, fiber 3's episode moving after it. What stalls is named too — the
    O-Retire of fiber 2 cannot cross fiber 2's **own** L-Finish, the lemma being stated at
    distinct fibers, and L-Leave and L-Unload are activation rules in neither clause. Theorem
    80(1)'s own argument meets this: it reduces to open episodes only after Lemma 79 has
    deleted the closing ones.
    """
    canonical = canonicalise(INTERLEAVED)
    assert canonical != INTERLEAVED
    assert [(step.rule, step.uid) for step in canonical.steps] == [
        ("O-Insert", 1),
        ("O-Insert", 2),
        ("O-Insert", 3),
        ("L-Begin", 1),
        ("L-Finish", 1),
        ("L-Begin", 2),
        ("L-Finish", 2),
        ("O-Retire", 2),
        ("L-Begin", 3),
        ("L-Finish", 3),
        ("L-Leave", 2),
        ("L-Unload", 2),
        ("O-Retire", 1),
        ("L-Leave", 1),
        ("L-Unload", 1),
    ]
    assert canonicalise(canonical) == canonical
    assert state_equiv(states(INTERLEAVED)[-1], states(canonical)[-1], EQ)


# --- delete_episode -------------------------------------------------------------------------


def test_delete_episode_leaves_the_endpoint_where_it_was() -> None:
    """Lemma 79: the surviving steps reach a state `≃_K`-equal to `γ^T`, and `≃` outside `R`.

    The episode deleted here instantiates nothing, so `R` is empty and the lemma's
    `≃`-equality outside `R` is `≃`-equality everywhere — which is why `state_equiv` is
    asserted as well as `store_equiv`. The lemma claims the second only outside `R`;
    `test_delete_episode_drops_the_names_the_episode_drew` is the case where `R` is not empty.
    """
    episode = episodes(INTERLEAVED, 2)[0]
    deleted = delete_episode(INTERLEAVED, episode)

    assert [(index, step.rule) for index, step in enumerate(deleted.steps) if step.uid == 2] == [
        (3, "O-Insert"),
        (7, "O-Retire"),
    ]
    assert store_equiv(states(deleted)[-1], states(INTERLEAVED)[-1], EQ)
    assert state_equiv(states(deleted)[-1], states(INTERLEAVED)[-1], EQ)
    assert states(deleted)[-1].fibers[2].state is FiberState.INACTIVE


def test_delete_episode_drops_the_names_the_episode_drew() -> None:
    """Lemma 79's `R`: "every step acting on a name of `R`" goes with the episode's own steps.

    Lemma 62(2) is why it has to: an O-Remove of a name nothing drew has no fiber to act on, so
    a trace that kept it would not be a history. The naive deletion is built here and `states`
    refuses it, which is what makes the clause load-bearing rather than decorative.
    """
    episode = episodes(INSTANTIATION, 1)[0]
    assert episode == Episode(uid=1, begin=1, end=5)
    deleted = delete_episode(INSTANTIATION, episode)

    assert deleted.steps == (
        Step("O-Insert", 1, insert=_INSTANTIATES),
        Step("O-Retire", 1),
    )
    assert state_equiv(states(deleted)[-1], states(INSTANTIATION)[-1], EQ)

    naive = dataclasses.replace(
        INSTANTIATION,
        steps=tuple(step for index, step in enumerate(INSTANTIATION.steps) if index not in {1, 2, 4, 5}),
    )
    with pytest.raises(Violation):
        states(naive)


def test_delete_episode_keeps_an_orchestration_step_inside_the_span() -> None:
    """ "The deleted steps of `n` edit no field but `θ_n`" — which is false of an O-Retire.

    The O-Retire that turns `target_n` typically falls inside the episode it closes, and
    Theorem 80(1) goes on to move that very step to the front, so it is not one of the
    episode's steps. Deleting it would also falsify the lemma's own `≃`-equality outside `R`,
    `≃` comparing `τ`.
    """
    episode = episodes(INTERLEAVED, 2)[0]
    assert episode.begin < 9 < (episode.end or 0)
    assert INTERLEAVED.steps[9] == Step("O-Retire", 2)
    deleted = delete_episode(INTERLEAVED, episode)
    assert Step("O-Retire", 2) in deleted.steps
    assert states(deleted)[-1].fibers[2].retired is True


def test_delete_episode_refuses_an_open_episode() -> None:
    """The lemma is stated at an episode that closes; an open one has no `γ^{u+1}`."""
    episode = episodes(INTERLEAVED, 3)[0]
    assert episode.end is None
    with pytest.raises(Violation) as raised:
        delete_episode(INTERLEAVED, episode)
    assert raised.value.claim == "Lemma 79"


def test_delete_episode_refuses_an_episode_of_another_trace() -> None:
    """An `Episode`'s indices are its own trace's step indices."""
    with pytest.raises(ValueError, match="span step indices"):
        delete_episode(FAILURE, Episode(uid=1, begin=1, end=14))


# --- bound ----------------------------------------------------------------------------------


def test_bound_is_theorem_73s_budget() -> None:
    """`S(n) ≤ (K+3)(V(n)+1)`, with `K = max len(e_n)` and `V(n)` eq. 60's target turns.

    The budget is pinned at a trace small enough to read both numbers off: one fiber whose
    program holds two iterations, so `K = 2`, and whose target turns once — from `⊥` at the
    state before its entry to the empty-but-real target of a fiber declaring nothing.
    """
    two_stages = Spec(
        provide=frozenset({DB, CACHE}),
        apply=(Stage("provide", key=DB, value="db"), Stage("provide", key=CACHE, value="cache")),
    )
    trace = _trace(
        Step("O-Insert", 1, insert=two_stages),
        Step("L-Begin", 1),
        Step("L-Iter", 1),
        Step("L-Finish", 1),
    )
    assert states(trace)[-1].fibers[1].state is FiberState.ACTIVE
    assert bound(trace) == frozendict({1: (2 + 3) * (1 + 1)})


def test_bound_counts_every_turn_of_the_target_view() -> None:
    """eq. 60's `V(n)` is a count of turns, not of episodes: a consumer's target turns when a
    provider arrives and again when its own O-Retire takes it away.

    Fiber 2 declares `DB` and is inserted before any provider, so its target is ⊥ at its entry,
    turns to `{DB: 1}` at fiber 1's L-Finish, and turns back to ⊥ at its own O-Retire — two
    turns against fiber 1's one, at the same `K = 1`, which is what makes the budget per fiber.
    """
    trace = _trace(
        Step("O-Insert", 1, insert=_PROVIDES_DB),  # 0
        Step("O-Insert", 2, insert=_NEEDS_DB),  # 1   target_2 = ⊥, DB unprovided
        Step("L-Begin", 1),  # 2
        Step("L-Finish", 1),  # 3  DB enters σ_γ: target_2 turns, once
        Step("L-Begin", 2),  # 4
        Step("L-Finish", 2),  # 5
        Step("O-Retire", 2),  # 6  τ_2: target_2 turns back to ⊥, twice
    )
    reached = states(trace)
    assert reached[-1].fibers[2].retired is True
    assert bound(trace) == frozendict({1: (1 + 3) * (1 + 1), 2: (1 + 3) * (2 + 1)})


def test_bound_holds_over_a_trace_of_lifecycle_steps() -> None:
    """The budget is a budget: every fiber's lifecycle steps fit inside it."""
    budget = bound(INTERLEAVED)
    assert frozenset(budget) == frozenset({1, 2, 3})
    for uid, allowance in budget.items():
        taken = sum(1 for step in INTERLEAVED.steps if step.uid == uid and step.rule in _EPISODIC)
        assert taken <= allowance


# --- writes and table1 ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "trace",
    _SWEPT,
    ids=[
        "interleaved",
        "instantiation",
        "failure",
        "concurrent",
        "monotone",
        "iterated",
        "diverted",
        "aborted",
    ],
)
def test_writes_match_table1(trace: Trace) -> None:
    """Lemma 59(1-5) as one mechanical check: `writes(γ^t, γ^{t+1}) ⊆ table1(step^t.rule)`.

    Over `NINE`, which is what the lemma is stated over; §4.4's tenth rule is excluded by
    `table1` itself. The second assertion is Lemma 59(5) with teeth: where Table 1 gives
    `Ψ^t = idΓ`, every cell the step moved is a cell of the fiber it acts on.
    """
    reached = states(trace)
    for index, step in enumerate(trace.steps):
        if step.rule not in NINE:
            continue
        moved = writes(reached[index], reached[index + 1])
        assert {cell.kind for cell in moved} <= table1(step.rule), (index, step)
        if step.rule in _IDENTITY_PSI:
            assert {cell.uid for cell in moved} <= {step.uid}, (index, step)


def test_the_sweep_takes_every_rule_of_the_nine() -> None:
    """The mechanical check is only as wide as the rules its traces take.

    `writes(γ^t, γ^{t+1}) ⊆ table1(step^t.rule)` is vacuous at a rule no trace applies, so a
    row could be wrong — or, as Table 1's L-Iter row is here, deliberately **narrower** than
    the printed fifth column — with nothing to say so. L-Iter and L-Divert are the two rules
    that need a program of more than one iteration to reach at all, `applicable` routing a
    forward step to L-Finish at one iteration or none, so this is the row that keeps `ITERATED`
    and the two `_diverted` traces in the sweep.
    """
    taken = frozenset(step.rule for trace in _SWEPT for step in trace.steps)
    assert frozenset(NINE) <= taken
    assert "L-Divert-Fail" in taken
    alternatives = frozenset(
        step.landing for trace in _SWEPT for step in trace.steps if step.rule == "L-Divert"
    )
    assert alternatives == frozenset({True, False})


def test_writes_split_the_two_alternatives_of_l_divert() -> None:
    """Table 1's fourth column branches inside the L-Divert row: `idΓ or pr₁ ∘ i`.

    A landing L-Divert performs the iteration it holds, so it writes a table — here the
    provider's, the binding its operation acts on. An aborting one is `idΓ` and writes no table
    anywhere, only the fiber's own control fields. Both are inside `table1("L-Divert")`, which
    is the union of the two cases, and the two are distinguished here so that the aborting case
    is more than a subset of the landing one.
    """
    assert DIVERTED.steps[7] == Step("L-Divert", 2, landing=True)
    assert ABORTED.steps[7] == Step("L-Divert", 2, landing=False)

    landed = writes(states(DIVERTED)[7], states(DIVERTED)[8])
    aborted = writes(states(ABORTED)[7], states(ABORTED)[8])

    assert Cell(uid=1, kind="table") in landed
    assert {cell.kind for cell in landed} == {"state", "remaining", "accumulator", "table"}
    assert not any(cell.kind == "table" for cell in aborted)
    assert {cell.kind for cell in aborted} == {"state", "remaining"}
    assert {cell.kind for cell in aborted} < {cell.kind for cell in landed} <= table1("L-Divert")


def test_table1_is_tight_at_a_step_that_moves_every_cell_it_names() -> None:
    """The rows are **narrower** than Table 1's fifth column read naively, and that is checked
    in the direction a subset test cannot see.

    The column names `θ_n`, and a row keeps only the constituents its own second and third
    columns can move: an L-Iter's `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀(i, g, ω)` becomes a `𝖱𝖾𝗅𝗈𝖺𝖽𝗂𝗇𝗀(i′, g ∘ h, ω)`, so
    neither the lifecycle tag nor the committed view can move there, and "every other row
    carries the `ω` of its premise into its conclusion unchanged" (paper line 2101). A row
    carrying a cell its rule cannot write would pass every `⊆` assertion in this module; it
    fails the equalities here, which hold at a step that moves each cell its row names.
    """
    for trace, index, rule in (
        (ITERATED, 2, "L-Iter"),
        (DIVERTED, 7, "L-Divert"),
        (INTERLEAVED, 8, "L-Finish"),
    ):
        reached = states(trace)
        assert trace.steps[index].rule == rule
        assert {cell.kind for cell in writes(reached[index], reached[index + 1])} == table1(rule), rule


def test_writes_reports_a_table_the_step_does_not_act_on() -> None:
    """Lemma 59(1)'s second disjunct, the one clause of the lemma a per-fiber reading misses:
    `σ_m^{t+1} ≠ σ_m^t` also "where `step^t` acts on an `n ≠ m` with `dom(σ_m) ∩ d_n ≠ ⌀`, in
    which case the two tables differ in values at keys of `d_n` alone and `dom(σ_m)` is
    unchanged".

    Step 8 is fiber 2's L-Finish, whose one iteration operates on `DB` — a binding fiber 1's
    table holds — and step 11 its L-Unload, whose accumulator writes the value back there. So
    both inventories carry a `table` cell at fiber **1**, with the domain of that table where
    it was, and `table` is a cell of both rules' rows.
    """
    reached = states(INTERLEAVED)
    assert (INTERLEAVED.steps[8], INTERLEAVED.steps[11]) == (Step("L-Finish", 2), Step("L-Unload", 2))
    for index in (8, 11):
        moved = writes(reached[index], reached[index + 1])
        assert Cell(uid=1, kind="table") in moved, index
        assert Cell(uid=2, kind="table") not in moved, index
        assert {cell.kind for cell in moved} <= table1(INTERLEAVED.steps[index].rule), index
        assert frozenset(reached[index].fibers[1].table) == frozenset(reached[index + 1].fibers[1].table)


def test_writes_reports_the_retire_an_accumulator_takes() -> None:
    """Table 1's note: "an L-Unload whose accumulator retires one carries those of the
    O-Retire row" — a write at a fiber the step does not act on."""
    reached = states(INSTANTIATION)
    assert INSTANTIATION.steps[5] == Step("L-Unload", 1)
    moved = writes(reached[5], reached[6])
    assert Cell(uid=2, kind="retired") in moved
    assert {cell.kind for cell in moved} <= table1("L-Unload")


def test_writes_names_no_cell_for_a_fiber_entering_or_leaving() -> None:
    """`dom(F_γ)` is Table 1's fifth column at O-Insert and O-Remove, and `CellKind` has no
    cell for it — so those two rules write nothing on a fiber already there."""
    reached = states(INSTANTIATION)
    assert frozenset(reached[1].fibers) != frozenset(reached[0].fibers)
    assert writes(reached[0], reached[1]) == frozenset()
    assert frozenset(reached[7].fibers) != frozenset(reached[6].fibers)
    assert writes(reached[6], reached[7]) == frozenset()
    assert table1("O-Insert") == frozenset()
    assert table1("O-Remove") == frozenset()


def test_table1_has_one_row_per_rule_of_the_nine() -> None:
    """Nine rows, each a set of cells, and no row for the tenth rule."""
    cells = frozenset(get_args(CellKind))
    assert all(table1(rule) <= cells for rule in NINE)
    assert table1("L-Leave") == frozenset({"state"})
    assert table1("O-Retire") == frozenset({"retired"})
    with pytest.raises(ValueError, match="NINE"):
        table1("L-Divert-Fail")


# --- §4.4's tenth rule ----------------------------------------------------------------------


def test_failure_is_a_skippable_step() -> None:
    """§1.8: `L-Divert-Fail` is an ordinary `Step` — `replay`, `transpose` and
    `delete_episode` treat it like any other — and `NINE` excludes it from Lemma 59.

    `replay` applies it where it is retained and drops it with the rest of the fiber's steps
    where it is skipped; `delete_episode` drops it as one of the episode's own steps;
    `transpose` refuses it for the clause its rule falls outside of, and refuses an ordinary
    L-Divert in the same place for the same claim; and `table1` has no row for it.
    """
    reached = states(FAILURE)
    assert reached[3].fibers[1].outcome == "boom"
    assert Cell(uid=1, kind="outcome") in writes(reached[2], reached[3])

    assert replay(FAILURE) == reached[-1]
    assert replay(FAILURE, skip={1}) == FAILURE.initial

    episode = episodes(FAILURE, 1)[0]
    assert episode == Episode(uid=1, begin=1, end=3)
    deleted = delete_episode(FAILURE, episode)
    assert deleted.steps == (Step("O-Insert", 1, insert=_PROVIDES_DB),)

    paired = _trace(
        Step("O-Insert", 1, insert=_PROVIDES_DB),
        Step("O-Insert", 2, insert=_PROVIDES_CACHE),
        Step("L-Begin", 1),
        Step("L-Divert-Fail", 1, error="boom"),
        Step("O-Retire", 2),
    )
    failed = transpose(paired, 3)
    diverted = transpose(
        dataclasses.replace(
            paired,
            steps=(*paired.steps[:3], Step("L-Divert", 1, landing=False), *paired.steps[4:]),
        ),
        3,
    )
    assert isinstance(failed, Violation)
    assert isinstance(diverted, Violation)
    assert failed.claim == diverted.claim == "Lemma 78"

    with pytest.raises(ValueError):
        table1("L-Divert-Fail")
