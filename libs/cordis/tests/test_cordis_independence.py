"""§3.3-3.4: Lemmas 32/35/38/39/41, Definitions 42/44/46 and Theorems 43/45/47 - independence
over `Operation`s, with `Key.commutative` as the supplied witness the port cannot check.

No production module is owned here. The suite drives three units' public functions:

- **U3**: `cordis.coeffects.apply_operation` (eq. 31's lift), and `plan_set`/`plan_unset` -
  Definition 20's extension and restriction, which is what a *provision stage* of Definition 30
  is made of and therefore what Theorem 47's disjointness hypothesis is about.
- **U9**: `cordis.calculus.store_equiv`/`store_equiv_at` - `≃_K` and `≃_S` (Definition 33,
  eq. 54). **Every state comparison the paper states up to `≃` is made through them**, never
  with `==`: "The commutation Definition 42 requires is read up to `≃` by Lemma 38, and reading
  it that way is what makes it attainable at all" (paper lines 1443-1445). A test that compared
  stores with `==` would assert something strictly stronger than the paper claims, and at a
  fresh-handle table it would assert something *false* (see `_TAGS` below).
- **U1**: `Operation`/`Coeffect`/`Key`/`Impl`/`Store`, and `conftest`'s `FakeHost`/`FakeFiber`/
  `FakeContext` for `Impl`'s identity fields.

`≃_k` is not asserted here, it is **computed**: `_indistinguishable_under` is Definition 31
(finite words of forward maps and yielded inverses, compared on definedness and outcomes) run to
a bounded word length, and each catalogue key carries the result as its own `Key.eq`, which
§1.2 fixes as `≃_k`. That one construction is what decides the paper's own division between the
commutative and the non-commutative keys, so the division is a *result* in this file rather than
a declaration:

- `_TAGS` (`commutative=True`): a fresh-handle table (paper lines 1470-1480) whose operation
  `_ALLOC` adds a supplied unique tag and **publishes no outcome**. Every word over it is
  defined and yields `None` throughout, so `≃_TAGS` is the total relation - "where the handles
  it hands out are compared by no operation of the key, no test observes them" (line 1484) -
  and the key is commutative *up to `≃`* while `==` separates `add 1 ∘ remove 1` from
  `remove 1 ∘ add 1`. `test_commutativity_is_read_up_to_the_key_equivalence` pins both halves.
  A *local* key rather than conftest's `IDS`: `IDS`'s declared value space is `int` and a table
  is a growing collection, which an `int` cannot represent. Fully local, so §1.2's
  one-`Key`-per-name sharing rule is not at stake - it names no realm any production wiring
  shares.
- `_FDS` (`commutative=False`): the *same* table algebra with the outcome **published**
  (`_SIZED_ALLOC` yields the size it allocated at), which is POSIX `open`'s lowest-descriptor
  requirement (lines 1489-1496). Its forward maps and inverses commute exactly as `_TAGS`'s do;
  only eq. 41's outcome clause fails, so it is the one key that isolates that clause, and the
  pair `(_TAGS, _FDS)` is the paper's "withholding an outcome its callers do not need can carry
  a key from one side of a division to the other" (lines 1497-1500) as an executed contrast.
- `_CHAIN` (`commutative=False`): paper line 1477's counterexample, `_INSERT_FRONT` a strict
  LIFO stack whose revert refuses to pop anything but its own front entry. The refusal is
  observable, so `≃_CHAIN` is *fine* and the key fails Definition 42 clause (1) outright.
- `_ONLY1`/`_ONLY2`: two keys with no `eq`, so `≃` at them is `==`. They carry Theorem 47's
  non-shared side, Lemma 35/39's off-`S` differences, and `_INCR`, an exact two-sided pair whose
  outcome is the displaced value - the one operation in the catalogue whose outcome makes
  eq. 41 say something at a *distinct* key (Theorem 45).
- `COUNTER` (conftest's): Lemma 38's and Theorem 43's `≃`-only vehicle - its `eq=lambda a, b:
  True` is the `≃_k` that "forgets a monotone counter" (paper lines 2416-2419), and `_BUMP`'s
  inverse deliberately does not rewind it.

Definition 40's `reach`/`𝔐(i)` are built as functions (`_reach`, `_generators`, `_monoid`) over
a stage tuple, because Definition 42's two clauses, Definition 44's eq. 41 and Theorem 47 are all
quantified over them and a hand-picked composite checks none of those quantifiers. `_independent`
is Definition 42 itself, and `_is_commutative` is Definition 44; both are decided over a bounded
probe set and a bounded word length, which is stated at each call rather than assumed.
"""

from collections.abc import Callable
from dataclasses import dataclass
from itertools import permutations
from typing import Any, Protocol

from libs.cordis.tests.conftest import COUNTER, FakeContext, FakeFiber, FakeHost

from cordis import Coeffect, FiberState, Impl, Key, KeyEq, Operation, Realm, Store
from cordis.calculus import EqLookup, Root, Row, State, store_equiv, store_equiv_at
from cordis.coeffects import apply_operation, plan_set, plan_unset

# --- Definition 31: a test over 𝒜, and the ≈_𝒜 it induces ------------------------------------

type _Letter = tuple[bool, Operation[Any, Any, Any], Any]
"""One letter of Definition 31's word: `(forward?, a, x)`.

A *forward* letter is `pr1 ∘ a(x)`, and it contributes `pr3` to the word's outcomes. An
*inverse* letter is the inverse `a(x)` yields, applied to the value the letters before it left.
Definition 31 does not say *where* a yielded inverse was yielded, and for every operation in
this file it does not matter: each `act` closes its `revert` over its argument alone, never over
the value it was applied to, so `pr2(a(x)(w))` is one map for every `w`. The letter is read as
the inverse yielded at the current value for that reason, and a catalogue operation whose
inverse depended on `w` would need the letter to carry `w` as well.
"""

type _Word = tuple[_Letter, ...]


def _words(
    ops: tuple[Operation[Any, Any, Any], ...], args: tuple[Any, ...], length: int, /
) -> tuple[_Word, ...]:
    """Every word over `𝒜 = ops` at the arguments `args`, up to `length` letters."""
    letters = tuple((forward, op, arg) for op in ops for arg in args for forward in (True, False))
    words: list[_Word] = [()]
    frontier: list[_Word] = [()]
    for _ in range(length):
        frontier = [(*word, letter) for word in frontier for letter in letters]
        words.extend(frontier)
    return tuple(words)


def _run_word(word: _Word, value: Any, /) -> tuple[Any, ...] | None:
    """Definition 31: the word's outcomes at `value`, or `None` where a precondition fails.

    "its outcomes are those the letters that are forward maps yield along the way, and it is
    undefined where a precondition fails" - a raise from `act` or from a yielded inverse is that
    failure, and `None` is distinct from the empty tuple the empty word yields.
    """
    outcomes: list[Any] = []
    current = value
    for forward, op, arg in word:
        try:
            nxt, revert, outcome = op.act(arg, current)
            if forward:
                current = nxt
                outcomes.append(outcome)
            else:
                current = revert(current)
        except KeyError, ValueError:
            return None
    return tuple(outcomes)


def _indistinguishable_under(
    ops: tuple[Operation[Any, Any, Any], ...], args: tuple[Any, ...], length: int = 3, /
) -> KeyEq[Any]:
    """`≈_𝒜` of Definition 31, as a `KeyEq` - which §1.2 fixes as what `Key.eq` holds.

    "Values `v`, `v'` are indistinguishable when every test over `𝒜` is defined at both or at
    neither and yields the same outcomes at both." Decided over the words of at most `length`
    letters at the arguments `args`, which is a *bound*, not the relation: a longer word or a
    wider argument set can only refine it. Each key below states the bound it is built at, and
    `test_coarsest_respected_equivalence` exhibits the separating word rather than relying on
    the enumeration to have found one.
    """
    enumerated = _words(ops, args, length)

    def related(left: Any, right: Any, /) -> bool:
        return all(_run_word(word, left) == _run_word(word, right) for word in enumerated)

    return related


# --- the toy catalogue (Operation/Coeffect, U1's types) -------------------------------------


def _alloc_act(
    handle: int, table: frozenset[int], /
) -> tuple[frozenset[int], Callable[[frozenset[int]], frozenset[int]], None]:
    """One entry of a fresh-handle table, publishing **no** outcome.

    "Two registrations name two entries whatever they register: either order leaves a table
    that answers every test alike, and either registration can be withdrawn while the other
    stands" (paper lines 1472-1474) - `frozenset.__or__`/`__sub__` are commutative outright, so
    the claim is literally true of this representation.

    Definition 8's witness holds at exactly the handles that are fresh for the table it is
    applied to, which is the paper's "each registration takes an entry of its own": at a
    colliding handle the forward map is the identity and the revert removes an entry that was
    already there. Definition 31 quantifies over *every* argument of `X_a`, so the enumeration
    below deliberately includes a colliding one - that is what lets a word observe membership
    once an outcome is published, and it is why `_FDS` lands on the other side of the division.
    """

    def revert(later: frozenset[int], /) -> frozenset[int]:
        return later - {handle}

    return table | {handle}, revert, None


_ALLOC: Operation[frozenset[int], int, None] = Operation("alloc", _alloc_act)


def _sized_alloc_act(
    handle: int, table: frozenset[int], /
) -> tuple[frozenset[int], Callable[[frozenset[int]], frozenset[int]], int]:
    """`_ALLOC` with the allocation's position **published** as its outcome.

    POSIX's own line: "`mmap` may return any unused address and `creat` may assign any unused
    inode, whereas `open` is required to return the lowest available descriptor, and that
    requirement alone is what stops two descriptor allocations from commuting" (lines 1493-1496).
    The state algebra is `_ALLOC`'s to the letter - same forward map, same inverse - so this
    operation differs from a commutative one in nothing but `pr3`, which is what makes it the
    witness that isolates eq. 41's outcome clause.
    """
    forward, revert, _ = _alloc_act(handle, table)
    return forward, revert, len(table)


_SIZED_ALLOC: Operation[frozenset[int], int, int] = Operation("sized_alloc", _sized_alloc_act)


def _insert_front_act(
    item: str, chain: tuple[str, ...], /
) -> tuple[tuple[str, ...], Callable[[tuple[str, ...]], tuple[str, ...]], None]:
    """Paper line 1477's middleware chain: insert at the front, revert only by popping that
    same front - "neither order can be withdrawn without disturbing the other"."""

    def revert(later: tuple[str, ...], /) -> tuple[str, ...]:
        if not later or later[0] != item:
            raise ValueError(
                f"popped {later[:1]!r}, not ({item!r},): removing out of insertion order is "
                f"exactly what an ordered chain's non-commutativity forbids (paper line 1477)"
            )
        return later[1:]

    return (item, *chain), revert, None


_INSERT_FRONT: Operation[tuple[str, ...], str, None] = Operation("insert_front", _insert_front_act)


def _incr_act(step: int, value: int, /) -> tuple[int, Callable[[int], int], int]:
    """`a(x)(v) = (v + x, λv'. v' - x, v)` - exact, state-independent, two-sided on the nose,
    and the one catalogue operation whose outcome **depends on the value it read**, which is
    what gives eq. 41 something to say at a distinct key (Theorem 45)."""
    return value + step, lambda v: v - step, value


_INCR: Operation[int, int, int] = Operation("incr", _incr_act)


def _bump_act(_step: int, counter: int, /) -> tuple[int, Callable[[int], int], None]:
    """A monotonic allocator whose inverse does **not** rewind it (paper lines 1133-1136's
    `free`, concretely): the forward map advances the counter and the "inverse" is the
    identity, witnessed only up to `COUNTER`'s own `≃_k` (`eq=lambda a, b: True`, conftest)."""
    return counter + 1, lambda v: v, None


_BUMP: Operation[int, int, None] = Operation("bump", _bump_act)

_TAG_ARGS: tuple[int, ...] = (1, 2)
"""The arguments `≃_TAGS`/`≃_FDS` are enumerated at. `1` collides with the handles the Lemma 32
values carry and `2` does not, which is what lets a word observe membership where an outcome
is published."""

_CHAIN_ARGS: tuple[str, ...] = ("a", "b")

_TAGS: Key[frozenset[int]] = Key("tags", commutative=True, eq=_indistinguishable_under((_ALLOC,), _TAG_ARGS))
"""Definition 46's witness, declared - and `≃_TAGS` **computed** from `_ALLOC`'s own tests,
which makes it the total relation (no outcome, every word defined)."""

_FDS: Key[frozenset[int]] = Key(
    "fds", commutative=False, eq=_indistinguishable_under((_SIZED_ALLOC,), _TAG_ARGS)
)
"""The same algebra with the outcome published: `≃_FDS` observes membership, and the key is
**not** commutative - eq. 41 alone is what rejects it."""

_CHAIN: Key[tuple[str, ...]] = Key(
    "chain", commutative=False, eq=_indistinguishable_under((_INSERT_FRONT,), _CHAIN_ARGS)
)
"""Paper line 1477's un-witnessed counterexample: an ordered chain. Its revert's refusal is
observable, so `≃_CHAIN` is fine and Definition 42 clause (1) fails at `≃` as well as at `==`."""

_ONLY1: Key[int] = Key("only1")
_ONLY2: Key[int] = Key("only2")
"""Theorem 47's two private keys, Lemma 35/39's off-`S` keys. No `eq`, so `≃` at them is `==`."""

_TAGS_COEFFECT: Coeffect[frozenset[int]] = Coeffect(_TAGS, (_ALLOC,))
"""The pair `(𝒱_k, 𝒜_k)` of Definition 29, completed by `_TAGS.commutative` - the coeffect
Definition 44 calls "commutative when any two operations of `𝒜_k` are independent"."""

_FDS_COEFFECT: Coeffect[frozenset[int]] = Coeffect(_FDS, (_SIZED_ALLOC,))
_CHAIN_COEFFECT: Coeffect[tuple[str, ...]] = Coeffect(_CHAIN, (_INSERT_FRONT,))
"""The same pair at the two un-witnessed keys."""


# --- Store/Impl plumbing, and ≃ through `calculus` ------------------------------------------


def _fiber(host: FakeHost, *keys: Key[Any, Any]) -> FakeFiber:
    """A fiber holding its own context, enough for `Impl`'s identity fields (R-C)."""
    fiber = FakeFiber(uid=host.fresh_uid(), provide=frozenset(keys))
    fiber.own_ctx = FakeContext(host, fiber)
    fiber.own_parent = fiber.own_ctx
    return fiber


def _store_at(fiber: FakeFiber, key: Key[Any, Any], value: Any, /) -> Store:
    """A one-binding `Store`, at `key`'s own diagonal realm (§1.2's default)."""
    return frozendict({key.own_realm: Impl(key, value, fiber, fiber.ctx)})


def _bind(store: Store, fiber: FakeFiber, key: Key[Any, Any], value: Any, /) -> Store:
    """Add (or replace) one binding, at `key`'s own diagonal realm."""
    return store | {key.own_realm: Impl(key, value, fiber, fiber.ctx)}


def _as_state(store: Store, /) -> State:
    """A `calculus.State` holding `store` as one ACTIVE fiber's table.

    `store_equiv` and `store_equiv_at` are stated over `γ` because `σ_γ^K` is the projection
    Definition 51 reads Definition 33 at; this suite's subject is a bare `Σ`, so the store is
    lifted into the one-row state whose projection it is. Nothing here reads a control field,
    which is exactly what `store_equiv` ignores.
    """
    row = Row(
        inject=frozendict(),
        provide=frozenset(),
        apply=(),
        parent=Root,
        table=store,
        retired=False,
        state=FiberState.ACTIVE,
        remaining=(),
        accumulator=(),
        committed=None,
    )
    return State(fibers=frozendict({0: row}), next_uid=1)


def _structural(left: Any, right: Any, /) -> bool:
    return bool(left == right)


def _key_eq(key: Key[Any, Any], /) -> KeyEq[Any]:
    """The default `EqLookup` §1.8 describes: the key's own `≃_k`, `==` for a key declaring none."""
    return key.eq or _structural


def _strict(_key: Key[Any, Any], /) -> KeyEq[Any]:
    """The `≃`-free `EqLookup`: every key read at `==`, for the tests that contrast the two
    readings or that assert the stronger claim where it happens to be true."""
    return _structural


_STRICT: EqLookup = _strict


type _Map = Callable[[Store], Store]
"""One transformation: a forward map of a stage, or an inverse one yielded. **Partial** - it
raises where Definition 20's or eq. 31's precondition fails, and `_at` reads that as undefined."""

type _StoreEq = Callable[[Store | None, Store | None], bool]


class _Refused(Exception):
    """A provision stage's precondition `k ∉ dom(σ)` (Definition 20), as a raise `_at` reads."""


def _at(f: _Map, store: Store | None, /) -> Store | None:
    """`f` at `store`, or `None` where either is undefined (Definition 31's "undefined where a
    precondition fails", carried through a composite)."""
    if store is None:
        return None
    try:
        return f(store)
    except KeyError, ValueError, _Refused:
        return None


def _equiv(eq: EqLookup, /) -> _StoreEq:
    """`≃_K` of eq. 54 lifted to the partial maps above, through `calculus.store_equiv`."""

    def same(left: Store | None, right: Store | None, /) -> bool:
        if left is None or right is None:
            return left is None and right is None
        return store_equiv(_as_state(left), _as_state(right), eq)

    return same


_SAME: _StoreEq = _equiv(_key_eq)
"""The comparison every claim stated up to `≃` is made at (each key's own `≃_k`)."""

_SAME_STRICTLY: _StoreEq = _equiv(_STRICT)
"""`≃` with every key read at `==`, for the one test that contrasts the two readings."""


# --- Definition 30's stages, Definition 40's reach and 𝔐(i) ---------------------------------


class _Stage(Protocol):
    """One iteration of a context-mediated iterator (Definition 30), in eq. 32's two forms."""

    def run(self, store: Store, /) -> tuple[Store, _Map, Any]:
        """`(δ, s, b)` - the state reached, the inverse yielded, the outcome. Raises where the
        stage's own precondition fails, which `_at` and `_yield_of` read as undefined."""
        ...


@dataclass(frozen=True, slots=True)
class _Perform:
    """eq. 32's first form: `a_Σ(x)(σ)`, through U3's `apply_operation`."""

    key: Key[Any, Any]
    op: Operation[Any, Any, Any]
    arg: Any

    def run(self, store: Store, /) -> tuple[Store, _Map, Any]:
        return apply_operation(self.op, self.arg, store, self.key.own_realm)


@dataclass(frozen=True, slots=True)
class _Provide:
    """eq. 32's second form: `set(k, v)`, through U3's `plan_set` and `plan_unset`.

    "A provision stage installs one binding, at a key no operation can create ... and yields the
    restriction `set` pairs with the extension (Definition 20)." `plan_set` is Definition 20's
    precondition decision and `plan_unset` is `σ ∖ ρ(k)`, so the stage is production code
    throughout and its refusal at an already-bound key is Definition 20's, not this file's.
    """

    key: Key[Any, Any]
    value: Any
    fiber: FakeFiber

    def run(self, store: Store, /) -> tuple[Store, _Map, Any]:
        decided = plan_set(store, frozendict(), self.key, frozenset({self.key}))
        if not isinstance(decided, Realm):
            raise _Refused(str(decided))
        realm, uid = decided, self.fiber.uid
        extended = store | {realm: Impl(self.key, self.value, self.fiber, self.fiber.ctx)}

        def restriction(later: Store, /) -> Store:
            return plan_unset(later, realm, uid)

        return extended, restriction, None


type _Iterator = tuple[_Stage, ...]
"""A context-mediated iterator as its stage sequence. No stage here branches on an outcome, so
a continuation is the remaining suffix and `pr3`'s "equal outcomes select one continuation"
(Definition 30) is structural - which is why `_yields_undisturbed` compares `pr2` and `pr3` and
reads the continuation off `_reach`."""


def _reach(iterator: _Iterator, /) -> tuple[_Iterator, ...]:
    """`reach(i)` of eq. 38: `i` and every iterator its continuations reach, the unit included."""
    return tuple(iterator[start:] for start in range(len(iterator) + 1))


def _forward_of(stage: _Stage, /) -> _Map:
    """`pr1 ∘ i'` for the iterator whose head is `stage`."""

    def f(store: Store, /) -> Store:
        reached, _inverse, _outcome = stage.run(store)
        return reached

    return f


def _yield_of(stage: _Stage, store: Store, /) -> tuple[_Map, Any] | None:
    """`pr2,3(i'(σ))`, or `None` where the stage is undefined at `σ`."""
    try:
        _reached, inverse, outcome = stage.run(store)
    except KeyError, ValueError, _Refused:
        return None
    return inverse, outcome


def _generators(iterator: _Iterator, probes: tuple[Store, ...], /) -> tuple[_Map, ...]:
    """The generating set of `𝔐(i)` (eq. 38): every reachable iterator's forward map, and the
    inverses it yields - taken at `probes` rather than at every `σ ∈ Γ`, which is the bound
    this suite decides Definition 40 at."""
    found: list[_Map] = []
    for suffix in _reach(iterator):
        if not suffix:
            continue  # the unit's forward map is id_Σ, which commutes with everything
        head = suffix[0]
        found.append(_forward_of(head))
        for probe in probes:
            yielded = _yield_of(head, probe)
            if yielded is not None:
                found.append(yielded[0])
    return tuple(found)


def _after(first: _Map, second: _Map, /) -> _Map:
    """`second ∘ first` - one word of the monoid extended by one letter."""

    def composed(store: Store, /) -> Store:
        return second(first(store))

    return composed


def _monoid(generators: tuple[_Map, ...], length: int, /) -> tuple[_Map, ...]:
    """The elements of `⟨generators⟩` of word length at most `length` - `id_Σ` included.

    Lemma 41(1) is the claim that checking the generators is enough; this is what makes the
    claim checkable rather than assumed, since it produces elements no generator names.
    """

    def identity(store: Store, /) -> Store:
        return store

    elements: list[_Map] = [identity]
    frontier: list[_Map] = list(elements)
    for _ in range(length):
        grown = [_after(element, generator) for element in frontier for generator in generators]
        elements.extend(grown)
        frontier = grown
    return tuple(elements)


def _commutes(f: _Map, g: _Map, probes: tuple[Store, ...], same: _StoreEq, /) -> bool:
    """`f ∘ g = g ∘ f` at `probes`, read up to `same` - eq. 39, and definedness with it."""
    return all(same(_at(f, _at(g, probe)), _at(g, _at(f, probe))) for probe in probes)


def _agrees(f: _Map, g: _Map, probes: tuple[Store, ...], same: _StoreEq, /) -> bool:
    """Two transformations as the same element of `Γ → Γ`, decided at `probes`."""
    return all(same(_at(f, probe), _at(g, probe)) for probe in probes)


def _yields_undisturbed(
    iterator: _Iterator,
    foreign: tuple[_Map, ...],
    probes: tuple[Store, ...],
    same: _StoreEq,
    /,
) -> bool:
    """eq. 40: `pr2,3(i'(g(σ))) = pr2,3(i'(σ))` for every reachable `i'`, foreign `g` and probe.

    The yielded inverse is compared **extensionally over the probes**, which is the only way two
    closures can be compared, and the outcome by equality - eq. 41's clause, which Definition 44
    adds to Definition 42 "an operation yielding an outcome as well".
    """
    for suffix in _reach(iterator):
        if not suffix:
            continue
        head = suffix[0]
        for g in foreign:
            for probe in probes:
                moved = _at(g, probe)
                if moved is None:
                    continue
                here, there = _yield_of(head, probe), _yield_of(head, moved)
                if (here is None) != (there is None):
                    return False
                if here is None or there is None:
                    continue
                if here[1] != there[1]:
                    return False
                if not all(same(_at(here[0], p), _at(there[0], p)) for p in probes):
                    return False
    return True


def _independent(
    one: _Iterator, other: _Iterator, probes: tuple[Store, ...], /, *, same: _StoreEq = _SAME
) -> bool:
    """Definition 42, both clauses, over `𝔐` of each - decided at `probes` and up to `same`.

    Clause (1) is checked on the generators, which Lemma 41(1) licenses and
    `test_generator_commutation_lifts` checks separately rather than taking on faith.
    """
    mine, theirs = _generators(one, probes), _generators(other, probes)
    if not all(_commutes(f, g, probes, same) for f in mine for g in theirs):
        return False
    return _yields_undisturbed(one, theirs, probes, same) and _yields_undisturbed(other, mine, probes, same)


def _is_commutative(
    coeffect: Coeffect[Any], args: tuple[Any, ...], probes: tuple[Store, ...], /, *, same: _StoreEq = _SAME
) -> bool:
    """Definition 44's "a key `k` is commutative when any two operations of `𝒜_k` are
    independent, an operation being held independent of itself as well".

    Every pair drawn from `𝒜_k × args`, the diagonal included, as one-stage iterators.
    """
    stages = [(_Perform(coeffect.key, op, arg),) for op in coeffect.operations for arg in args]
    return all(_independent(one, other, probes, same=same) for one in stages for other in stages)


# --- applying and reverting a family ---------------------------------------------------------


def _apply_in_order(stages: _Iterator, gamma0: Store, /) -> tuple[Store, tuple[_Map, ...]]:
    """Theorem 43's setup: apply `e_1, ..., e_n` in order from `gamma0`, returning the final
    state and each `g_i` - the inverse `e_i` yielded **where it was applied**, never
    recomputed later."""
    store = gamma0
    inverses: list[_Map] = []
    for stage in stages:
        store, inverse, _outcome = stage.run(store)
        inverses.append(inverse)
    return store, tuple(inverses)


def _revert_in_order(final: Store, inverses: tuple[_Map, ...], order: tuple[int, ...], /) -> Store:
    """Theorem 43's conclusion, literally: apply the `n` inverses at `final`, in `order`."""
    store = final
    for i in order:
        store = inverses[i](store)
    return store


def _reaching(
    final: Store, inverses: tuple[_Map, ...], gamma0: Store, /, *, same: _StoreEq = _SAME
) -> frozenset[tuple[int, ...]]:
    """The permutations whose revert order reaches `gamma0` - the set, not a count, so a test
    can say *which* one survives at a key that is not commutative."""
    found: list[tuple[int, ...]] = []
    for order in permutations(range(len(inverses))):
        try:
            if same(_revert_in_order(final, inverses, order), gamma0):
                found.append(order)
        except KeyError, ValueError, _Refused:
            continue
    return frozenset(found)


# --- Lemma 32: ≈_𝒜 is the coarsest respected equivalence ------------------------------------


def test_coarsest_respected_equivalence() -> None:
    """Lemma 32, both clauses, over `≈_𝒜` as Definition 31 builds it.

    Clause (1): `≈_𝒜` is an equivalence every operation of `𝒜` respects - checked by running
    the enumeration, not by asserting a hand-written predicate. Clause (2): every equivalence
    the operations respect is contained in `≈_𝒜`, which "doubles as the proof principle for
    `≃_k`: to relate two values, exhibit an equivalence the operations respect that contains the
    pair" (paper line 1177). Equality is such an equivalence and the containment is **proper**,
    so the clause says something here.

    The pair is the paper's own renaming example (lines 1480-1483): `{1, 2}` and `{90, 91}` are
    related when the handles are published by no operation and separated the moment one is, and
    the separating word is exhibited rather than inferred from the enumeration.
    """
    withheld, published = _TAGS.eq, _FDS.eq
    assert withheld is not None and published is not None
    left, right, middle = frozenset({1, 2}), frozenset({90, 91}), frozenset({5, 6})

    # clause (1), on `≈_{_ALLOC}`: an equivalence - reflexive, symmetric, transitive ...
    assert withheld(left, left)
    assert withheld(left, right) and withheld(right, left)
    assert withheld(left, middle) and withheld(middle, right) and withheld(left, right)

    # ... every operation of 𝒜 respects: related values give related successors, inverses
    # carrying related values to related values, and equal outcomes
    for arg in _TAG_ARGS:
        l_after, l_revert, l_outcome = _ALLOC.act(arg, left)
        r_after, r_revert, r_outcome = _ALLOC.act(arg, right)
        assert withheld(l_after, r_after)
        assert l_outcome == r_outcome
        assert withheld(l_revert(l_after), r_revert(r_after))

    # clause (2) and the renaming example together: equality is an equivalence every operation
    # respects, so clause (2) puts it inside `≈_𝒜` - and the containment is **proper**, which is
    # what stops the clause being vacuous here and is the paper's own "`≃_k` relates two heaps up
    # to a renaming of handles" (line 1485): no test over `𝒜 = {_ALLOC}` observes a handle
    assert left != right
    assert withheld(left, right)

    # the other side of the division (lines 1489-1500): publish the outcome and the same pair is
    # separated, by this word - one allocation of a handle `left` already holds
    word: _Word = ((True, _SIZED_ALLOC, 1), (True, _SIZED_ALLOC, 1))
    assert _run_word(word, left) == (2, 2)
    assert _run_word(word, right) == (2, 3)
    assert not published(left, right)

    # and `≈_{_SIZED_ALLOC}` is still strictly coarser than `==`: two tables differing only at a
    # handle no argument names answer every test alike
    assert frozenset({2, 90}) != frozenset({2, 91})
    assert published(frozenset({2, 90}), frozenset({2, 91}))

    # the other half of Definition 31 - "every test ... is defined at both or at neither" -
    # which an outcome-free operation set can only separate on: `_INSERT_FRONT`'s yielded
    # inverse refuses a front that is not its own, so one word is defined at one value and not
    # at the other, and `≃_CHAIN` is fine for that reason alone
    chain_eq = _CHAIN.eq
    assert chain_eq is not None
    pop_a: _Word = ((False, _INSERT_FRONT, "a"),)
    assert _run_word(pop_a, ("a",)) == ()
    assert _run_word(pop_a, ("b",)) is None
    assert not chain_eq(("a",), ("b",))


# --- Lemma 35: respect is f ≃_S f, not reflexivity ------------------------------------------


def test_respect_is_nontrivial(host: FakeHost) -> None:
    """Lemma 35: on maps, `≃_S` is a **partial** equivalence - symmetric and transitive, so two
    related maps each respect it - and respect (`f ≃_S f`) is therefore a condition and not a
    given: "Reflexivity is the one property the function former does not preserve ... A map that
    branches on a key outside `S` is the case that separates them, respecting `≃` and failing to
    respect `≃_S`" (paper lines 1226-1236).

    Read over real `Store`s through `calculus.store_equiv_at` (`≃_S`) and `store_equiv` (`≃`),
    with `S = {_ONLY1}` and `K = {_ONLY1, _ONLY2}`, which is Definition 34's function clause at
    the only two base cases the port has.
    """
    fiber = _fiber(host, _ONLY1, _ONLY2)
    S = frozenset({_ONLY1})
    K = frozenset({_ONLY1, _ONLY2})

    def store(one: int, two: int, /) -> Store:
        return _bind(_store_at(fiber, _ONLY1, one), fiber, _ONLY2, two)

    pool = tuple(store(one, two) for one in (0, 1) for two in (0, 1))

    def pairs(keys: frozenset[Key[Any, Any]], /) -> tuple[tuple[Store, Store], ...]:
        """The `γ ≃_keys γ'` the function clause quantifies over - the *hypothesis*, which is
        why `related` below cannot reuse one fixed sample for both key sets: "`≃ ⊆ ≃_S` weakens
        the hypothesis and the conclusion together" (paper line 1234)."""
        return tuple(
            (left, right)
            for left in pool
            for right in pool
            if store_equiv_at(_as_state(left), _as_state(right), keys, _key_eq)
        )

    # a `≃_S`-related pair that `≃` separates - so the two key sets really are two conditions
    assert len(pairs(S)) > len(pairs(K))
    assert any(not store_equiv(_as_state(left), _as_state(right), _key_eq) for left, right in pairs(S))

    def related(f: _Map, g: _Map, keys: frozenset[Key[Any, Any]], /) -> bool:
        """Definition 34's function clause at `keys`: `f ≃_keys g` iff **every** pair of
        `≃_keys`-related inputs is carried to a `≃_keys`-related pair of outputs. Decided over
        `pool`, which is the bound."""
        return all(
            store_equiv_at(_as_state(f(left)), _as_state(g(right)), keys, _key_eq)
            for left, right in pairs(keys)
        )

    def bump(store_: Store, /) -> Store:
        impl = store_[_ONLY1.own_realm]
        return _bind(store_, fiber, _ONLY1, impl.value + 1)

    def bump_twice_off_s(store_: Store, /) -> Store:
        """`bump`, and a write at a key outside `S` - a genuinely different map, `≃_S`-related
        to `bump` and not `≃`-related to it."""
        return _bind(bump(store_), fiber, _ONLY2, 99)

    def branches_off_s(store_: Store, /) -> Store:
        """The separating witness: it reads `_ONLY2`, which lies outside `S`."""
        impl = store_[_ONLY1.own_realm]
        step = 1 if store_[_ONLY2.own_realm].value == 0 else 2
        return _bind(store_, fiber, _ONLY1, impl.value + step)

    # the witness, both halves, which is what "respect is a condition rather than a given"
    # means: it respects `≃` and fails to respect `≃_S`
    assert related(branches_off_s, branches_off_s, K)
    assert not related(branches_off_s, branches_off_s, S)

    # the lemma itself: `≃_S` on maps is symmetric and transitive, so two related maps each
    # respect it - `bump` and `bump_twice_off_s` are two genuinely *different* maps, related at S
    assert related(bump, bump_twice_off_s, S)
    assert related(bump_twice_off_s, bump, S)  # symmetry
    assert related(bump, bump, S)  # transitivity through the middle map: respect follows
    assert related(bump_twice_off_s, bump_twice_off_s, S)

    # ... and relatedness at S does not give relatedness at K, so the two are two conditions of
    # which neither implies the other (paper lines 1233-1234)
    assert not related(bump, bump_twice_off_s, K)
    assert related(bump, bump, K)  # a map confined to S respects both


# --- Lemma 38: ≃-substitution is sound for Theorems 7/16 ------------------------------------


def test_equivalence_substitution(host: FakeHost) -> None:
    """Lemma 38: "every equality of states asserted in Section 3.1 holds with `=` replaced by
    `≃`, and the accumulator of every state reachable from `(γ0, id_Γ)` respects `≃`".

    Both halves, at `COUNTER`, whose `eq=lambda a, b: True` (conftest) is the `≃_k` that
    "forgets a monotone counter" (paper lines 2416-2419): `_BUMP`'s own inverse does not rewind
    it, so Theorem 7's literal `=` fails exactly where `≃` still holds. Theorem 7 is about the
    **accumulator**, so the sequence here is three stages deep and the inverses are composed
    LIFO, newest first - which is what `φ` is.
    """
    fiber = _fiber(host, COUNTER, _ONLY1)
    gamma0 = _bind(_store_at(fiber, COUNTER, 0), fiber, _ONLY1, 0)
    stages: _Iterator = (
        _Perform(COUNTER, _BUMP, 1),
        _Perform(_ONLY1, _INCR, 5),
        _Perform(COUNTER, _BUMP, 1),
    )

    final, inverses = _apply_in_order(stages, gamma0)
    assert final[COUNTER.own_realm].value == 2
    assert final[_ONLY1.own_realm].value == 5

    def accumulator(store: Store, /) -> Store:
        """`φ` - the inverses composed LIFO, which is what Theorem 7 applies at `γ_n`."""
        return _revert_in_order(store, inverses, tuple(reversed(range(len(inverses)))))

    recovered = accumulator(final)

    # the first half: Theorem 7's literal `=` fails ...
    assert recovered != gamma0
    assert recovered[COUNTER.own_realm].value == 2
    # ... and holds with `=` read as `≃`
    assert store_equiv(_as_state(recovered), _as_state(gamma0), _key_eq)
    # the key outside COUNTER is recovered exactly, so the failure is COUNTER's alone and not a
    # blanket `≃` that forgives everything
    assert recovered[_ONLY1.own_realm].value == 0
    assert not store_equiv(_as_state(recovered), _as_state(gamma0), _STRICT)

    # the second half: `φ` **respects** `≃` - at two `≃`-related states it lands `≃`-related.
    # The pair differs at COUNTER, which `≃` forgets, and agrees at `_ONLY1`, which it does not.
    moved = _bind(final, fiber, COUNTER, 41)
    assert store_equiv(_as_state(moved), _as_state(final), _key_eq)
    assert store_equiv(_as_state(accumulator(moved)), _as_state(accumulator(final)), _key_eq)
    assert accumulator(moved)[_ONLY1.own_realm].value == accumulator(final)[_ONLY1.own_realm].value


# --- Lemma 39: a stage's shape fixes the S it is witnessed at -------------------------------


def test_stage_shape_fixes_S(host: FakeHost) -> None:
    """Lemma 39: a sequence of stages lies in `ℑΣ^S` for `S` the keys its stages name - "in
    particular `i` and every inverse it yields respect `≃_S`, and the witnesses hold at
    equality" (paper lines 1293-1295).

    Three claims, which is what the lemma says and what the previous version of this test left
    at one: **confinement** ("a stage reads the key it performs at and nothing else", line 1297)
    at every intermediate state, not only at the end; **respect of `≃_S`** - two states agreeing
    at `S` and differing off it are carried to states that agree at `S`, with **equal
    outcomes**; and the **witness at equality** - the stages' own inverses, newest first,
    restore the touched keys exactly rather than merely up to `≃`.
    """
    fiber = _fiber(host, _TAGS, _CHAIN, _ONLY1)
    S: frozenset[Key[Any, Any]] = frozenset({_TAGS, _CHAIN})

    def gamma(off_s: int, /) -> Store:
        return _bind(_bind(_store_at(fiber, _ONLY1, off_s), fiber, _TAGS, frozenset()), fiber, _CHAIN, ())

    stages: _Iterator = (_Perform(_TAGS, _ALLOC, 1), _Perform(_CHAIN, _INSERT_FRONT, "mw"))
    gamma0 = gamma(0)

    # confinement, at every intermediate state
    store1, inv1, out1 = stages[0].run(gamma0)
    assert store1[_ONLY1.own_realm] is gamma0[_ONLY1.own_realm]  # off S: byte-identical
    store2, inv2, out2 = stages[1].run(store1)
    assert store2[_ONLY1.own_realm] is gamma0[_ONLY1.own_realm]  # still, after stage 2

    # the witness holds at **equality**, not merely up to `≃`: newest-first restores `γ0` exactly
    assert inv1(inv2(store2)) == gamma0

    # respect of `≃_S`: from a state differing only outside S, the same stages reach a state
    # `≃_S`-related to the first, with equal outcomes, and the inverses they yield agree at S too
    other0 = gamma(7)
    assert store_equiv_at(_as_state(gamma0), _as_state(other0), S, _key_eq)
    assert not store_equiv(_as_state(gamma0), _as_state(other0), _key_eq)
    other1, other_inv1, other_out1 = stages[0].run(other0)
    other2, other_inv2, other_out2 = stages[1].run(other1)
    assert (out1, out2) == (other_out1, other_out2)
    assert store_equiv_at(_as_state(store2), _as_state(other2), S, _key_eq)
    assert store_equiv_at(
        _as_state(inv1(inv2(store2))), _as_state(other_inv1(other_inv2(other2))), S, _key_eq
    )

    # ... and the key outside S never entered S's reading in the first place
    assert other2[_ONLY1.own_realm].value == 7


# --- Lemma 41: commutation is settled on the generators -------------------------------------


def test_generator_commutation_lifts(host: FakeHost) -> None:
    """Lemma 41, both clauses.

    (1) "if every generator of `𝔐(e1)` commutes with every generator of `𝔐(e2)`, then every
    element of `𝔐(e1)` commutes with every element of `𝔐(e2)`" - the hypothesis is checked on
    the four generator pairs Definition 42's note names (paper line 1374), and the conclusion is
    then checked over the *generated* monoids up to word length three, which contains elements
    no generator names. Checking the conclusion is the whole point: it is what makes
    `_independent` entitled to decide clause (1) on generators alone.

    (2) "`⋄` enlarges no transformation monoid": `𝔐(e1 ⋄ e2) ⊆ ⟨𝔐(e1) ∪ 𝔐(e2)⟩`. By Definition 9
    the composite's forward map is `(pr1 ∘ e1) ∘ (pr1 ∘ e2)` and the inverse it yields is `s ∘ t`
    for an `s` yielded by `e2` and a `t` yielded by `e1`, so every generator of the composite is
    a word over the generators of the two - exhibited here as membership of the joint monoid,
    together with the fact that neither composite is a generator of either monoid on its own,
    which is what makes the containment say something.

    Everything here is read at `_SAME_STRICTLY`, `==` at every key: `≃_TAGS` is the *total*
    relation (the module docstring says why), so a commutation checked at `≃_TAGS` would hold
    whatever the maps did. At distinct tags the commutation holds at `==`, which is the stronger
    claim, and `test_commutativity_is_read_up_to_the_key_equivalence` is where the weaker reading
    is the subject rather than the instrument.
    """
    fiber = _fiber(host, _TAGS)
    gamma0 = _store_at(fiber, _TAGS, frozenset())
    e1: _Iterator = (_Perform(_TAGS, _ALLOC, 1),)
    e2: _Iterator = (_Perform(_TAGS, _ALLOC, 2),)
    probes = (
        gamma0,
        _bind(gamma0, fiber, _TAGS, frozenset({1})),
        _bind(gamma0, fiber, _TAGS, frozenset({1, 2})),
    )

    yielded1, yielded2 = _yield_of(e1[0], gamma0), _yield_of(e2[0], gamma0)
    assert yielded1 is not None and yielded2 is not None
    f1, g1 = _forward_of(e1[0]), yielded1[0]
    f2, g2 = _forward_of(e2[0]), yielded2[0]

    # the hypothesis: Definition 42's four pairs on the generators (paper line 1374)
    for left, right in ((f1, f2), (g1, g2), (f1, g2), (g1, f2)):
        assert _commutes(left, right, probes, _SAME_STRICTLY)

    # the conclusion: every element of the two *generated* monoids commutes, not only the four
    gens1, gens2 = _generators(e1, probes), _generators(e2, probes)
    mine, theirs = _monoid(gens1, 3), _monoid(gens2, 3)
    assert len(mine) > len(gens1)  # the monoid holds elements no generator names
    assert all(_commutes(f, g, probes, _SAME_STRICTLY) for f in mine for g in theirs)

    # clause (2): `⋄`'s own two generators are words over the union, and neither is a generator
    def diamond_forward(store: Store, /) -> Store:
        return f1(f2(store))

    def diamond_inverse(store: Store, /) -> Store:
        return g2(g1(store))

    joint = _monoid(gens1 + gens2, 2)
    for composite in (diamond_forward, diamond_inverse):
        assert any(_agrees(element, composite, probes, _SAME_STRICTLY) for element in joint)
        assert not any(_agrees(generator, composite, probes, _SAME_STRICTLY) for generator in gens1 + gens2)


# --- Definition 42: independence is strictly stronger than ⋄-commutation --------------------


def test_independence_vs_diamond_commutation(host: FakeHost) -> None:
    """Definition 42: independence is strictly stronger than `⋄`-commutation (paper lines
    1376-1380).

    `e1` and `e2` both add 10 at `_ONLY1`; `e1`'s inverse is the state-independent `λδ. δ - 10`
    and `e2`'s is a **snapshot** of whatever state `e2` was itself applied at. `⋄` only ever
    invokes an inverse immediately, bracketing the state its own application produced, so both
    orders of `e1 ⋄ e2` reach the same forward state *and* the same composite inverse.
    Independence additionally asks what `e2` yields *after a foreign transformation runs first*
    - clause (2) - and that is where it fails.

    `⋄` is built by hand here rather than through `cordis.effects.compose_effects`, and the
    reason is structural, not a shortcut: `Callback = Callable[[], Effect]` threads no state at
    all (the port's effects mutate in place), so `compose_effects` cannot represent a
    state-passing `Γ → Γ × (Γ → Γ)` pair, which is the only level at which "the two orders agree
    on the composite inverse" can be stated. `compose_effects`'s own `⋄` law is property-tested
    at Theorem 10 in `test_cordis_effects.py`. The failure of clause (2) is then checked a second
    time through `_independent`, which is production-driven throughout.
    """
    fiber = _fiber(host, _ONLY1)
    gamma0 = _store_at(fiber, _ONLY1, 7)

    def write(store: Store, value: int, /) -> Store:
        return _bind(store, fiber, _ONLY1, value)

    def read(store: Store, /) -> int:
        return int(store[_ONLY1.own_realm].value)

    def e1(store: Store, /) -> tuple[Store, _Map]:
        return write(store, read(store) + 10), lambda later: write(later, read(later) - 10)

    def e2(store: Store, /) -> tuple[Store, _Map]:
        snapshot = store
        return write(store, read(store) + 10), lambda _later: snapshot

    def diamond(
        first: Callable[[Store], tuple[Store, _Map]],
        second: Callable[[Store], tuple[Store, _Map]],
        store: Store,
        /,
    ) -> tuple[Store, _Map]:
        """`first ⋄ second` (Definition 9): `second` performs, then `first`, each inverse
        entering the composite at the state its own application produced."""
        delta, t = second(store)
        epsilon, s = first(delta)
        return epsilon, lambda later: t(s(later))

    forward_12, inverse_12 = diamond(e1, e2, gamma0)
    forward_21, inverse_21 = diamond(e2, e1, gamma0)

    assert read(forward_12) == read(forward_21) == 27  # `⋄`'s composite forward map agrees
    probe = write(gamma0, 12345)
    assert _SAME(inverse_12(forward_12), inverse_21(forward_21))
    assert _SAME(inverse_12(probe), inverse_21(probe))  # ... and its inverse, as a map
    assert read(inverse_12(probe)) == 7

    # clause (2): a *foreign* generator of 𝔐(e1), run on its own rather than as part of one ⋄
    # step, changes what e2 yields - which ⋄-commutation never has to answer for
    def f1(store: Store, /) -> Store:
        return e1(store)[0]

    _undisturbed, g2_at_gamma = e2(gamma0)
    _disturbed, g2_after_f1 = e2(f1(gamma0))
    assert read(g2_at_gamma(probe)) == 7
    assert read(g2_after_f1(probe)) == 17
    assert not _SAME(g2_at_gamma(probe), g2_after_f1(probe))

    # the same conclusion through the production-driven checker, over two stages at one
    # non-commutative key: `_CHAIN` is independent of nothing, itself included
    chain0 = _store_at(fiber, _CHAIN, ())
    chain_probes = (
        chain0,
        _bind(chain0, fiber, _CHAIN, ("a",)),
        _bind(chain0, fiber, _CHAIN, ("b", "a")),
    )
    assert not _independent(
        (_Perform(_CHAIN, _INSERT_FRONT, "a"),),
        (_Perform(_CHAIN, _INSERT_FRONT, "b"),),
        chain_probes,
    )
    # ... while the commutative key's two allocations are independent, so the checker
    # discriminates rather than rejecting everything. Read at `==`, because `≃_TAGS` is the
    # total relation and would accept anything (see the module docstring).
    tags0 = _store_at(fiber, _TAGS, frozenset())
    tag_probes = (tags0, _bind(tags0, fiber, _TAGS, frozenset({1})))
    assert _independent(
        (_Perform(_TAGS, _ALLOC, 1),),
        (_Perform(_TAGS, _ALLOC, 2),),
        tag_probes,
        same=_SAME_STRICTLY,
    )


# --- Theorem 43: every permutation of the inverses reaches γ0 -------------------------------


def test_reverts_reorder_for_all_permutations(host: FakeHost) -> None:
    """Theorem 43: pairwise independent effects applied in order from `γ0`, their inverses
    applied in the order of **any** permutation of `{1, ..., n}`, reach `γ0`.

    The **hypothesis is asserted, not assumed**: the family is checked pairwise independent
    through `_independent` before the conclusion is checked over every permutation at `n = 4`.
    Each `e_i` allocates its own tag at the fresh-handle table `_TAGS`, which is the family
    Definition 44's witness is about, and at distinct tags the conclusion holds at `==` as well
    as at `≃` - the stronger claim, asserted because it is true here.

    The second half runs the same theorem at `COUNTER`, where the conclusion holds **only** up
    to `≃`: `_BUMP`'s inverse is the identity, so no permutation can restore the counter, and
    `==` would reject what the paper asserts (lines 2416-2419).
    """
    fiber = _fiber(host, _TAGS, COUNTER)
    gamma0 = _store_at(fiber, _TAGS, frozenset())
    stages: _Iterator = tuple(_Perform(_TAGS, _ALLOC, tag) for tag in (10, 20, 30, 40))
    probes = (
        gamma0,
        _bind(gamma0, fiber, _TAGS, frozenset({10})),
        _bind(gamma0, fiber, _TAGS, frozenset({10, 20, 30, 40})),
    )

    # the hypothesis - at `==`, since `≃_TAGS` is the total relation and would supply the
    # hypothesis for free (the module docstring says why)
    assert all(
        _independent((one,), (other,), probes, same=_SAME_STRICTLY)
        for one in stages
        for other in stages
        if one is not other
    )

    final, inverses = _apply_in_order(stages, gamma0)
    assert final[_TAGS.own_realm].value == frozenset({10, 20, 30, 40})

    # the conclusion, at every one of the 4! permutations - and at `==`, which the fresh-tag
    # family satisfies
    assert _reaching(final, inverses, gamma0, same=_SAME_STRICTLY) == frozenset(permutations(range(4)))
    for order in permutations(range(len(stages))):
        assert _revert_in_order(final, inverses, order) == gamma0

    # the same theorem where `==` is the wrong reading
    counter0 = _store_at(fiber, COUNTER, 0)
    bumps: _Iterator = tuple(_Perform(COUNTER, _BUMP, 1) for _ in range(3))
    counter_probes = (counter0, _bind(counter0, fiber, COUNTER, 9))
    assert all(
        _independent((one,), (other,), counter_probes, same=_SAME_STRICTLY)
        for one in bumps
        for other in bumps
        if one is not other
    )
    counter_final, counter_inverses = _apply_in_order(bumps, counter0)
    assert counter_final[COUNTER.own_realm].value == 3
    assert _reaching(counter_final, counter_inverses, counter0) == frozenset(permutations(range(3)))
    # the `≃` reading is load-bearing here and not decoration: **no** permutation reaches `γ0`
    # at `==`, which is what lines 2416-2419 say of a monotone allocator
    assert _reaching(counter_final, counter_inverses, counter0, same=_SAME_STRICTLY) == frozenset()
    for order in permutations(range(len(bumps))):
        reverted = _revert_in_order(counter_final, counter_inverses, order)
        assert reverted != counter0  # `==` rejects Theorem 43's conclusion here ...
        assert store_equiv(_as_state(reverted), _as_state(counter0), _key_eq)  # ... `≃` does not


# --- Definition 44/46: a fresh-handle table key is commutative, an ordered chain is not -----


def test_witnessed_and_unwitnessed_keys(host: FakeHost) -> None:
    """Definition 44/46: a fresh-handle table key is commutative and an ordered chain is not
    (paper line 1477) - decided by **running Definition 44** over each coeffect's whole operation
    set `𝒜_k` (`_is_commutative`), with the declared `Key.commutative` then checked to agree.
    Asserting the field alone would assert this file's own `Key(...)` call.

    The behavioural contrast is run through the same harness Theorem 43 uses, so it is between
    identical code paths and not two notions of "works": at `_TAGS` every permutation of the
    three inverses reaches `γ0`; at `_CHAIN` **only reverse-insertion order** does, which the
    test names rather than counting, the other five refusing outright (`_INSERT_FRONT`'s strict
    pop) because popping out of order is what a non-commutative key's inverse cannot tolerate.
    """
    tags_fiber = _fiber(host, _TAGS)
    tags_gamma0 = _store_at(tags_fiber, _TAGS, frozenset())
    tags_probes = (
        tags_gamma0,
        _bind(tags_gamma0, tags_fiber, _TAGS, frozenset({1})),
        _bind(tags_gamma0, tags_fiber, _TAGS, frozenset({1, 2, 3})),
    )
    chain_fiber = _fiber(host, _CHAIN)
    chain_gamma0 = _store_at(chain_fiber, _CHAIN, ())
    chain_probes = (
        chain_gamma0,
        _bind(chain_gamma0, chain_fiber, _CHAIN, ("a",)),
        _bind(chain_gamma0, chain_fiber, _CHAIN, ("c", "b", "a")),
    )

    # Definition 44, run over each coeffect's whole `𝒜_k`: the declared witness agrees with the
    # operation set at both keys. `_TAGS` is accepted because `≃_TAGS` relates what `==`
    # separates, which is the paper's own reading and is the subject of
    # `test_commutativity_is_read_up_to_the_key_equivalence`; the checker is not merely
    # permissive, since it rejects `_CHAIN` here and `_FDS` in the next test at the same reading.
    assert _is_commutative(_TAGS_COEFFECT, _TAG_ARGS, tags_probes) is True
    assert _TAGS_COEFFECT.key.commutative is True
    assert _is_commutative(_CHAIN_COEFFECT, _CHAIN_ARGS, chain_probes) is False
    assert _CHAIN_COEFFECT.key.commutative is False

    # the behavioural contrast, through Theorem 43's harness, both sides read at `==`
    (tags_op,) = _TAGS_COEFFECT.operations
    tags_stages: _Iterator = tuple(_Perform(_TAGS, tags_op, tag) for tag in (1, 2, 3))
    tags_final, tags_inverses = _apply_in_order(tags_stages, tags_gamma0)
    assert tags_final[_TAGS.own_realm].value == frozenset({1, 2, 3})
    assert _reaching(tags_final, tags_inverses, tags_gamma0, same=_SAME_STRICTLY) == frozenset(
        permutations(range(3))
    )
    for order in permutations(range(3)):  # and on the `Store` itself, realm and `Impl` included
        assert _revert_in_order(tags_final, tags_inverses, order) == tags_gamma0

    (chain_op,) = _CHAIN_COEFFECT.operations
    chain_stages: _Iterator = tuple(_Perform(_CHAIN, chain_op, item) for item in ("a", "b", "c"))
    chain_final, chain_inverses = _apply_in_order(chain_stages, chain_gamma0)
    assert chain_final[_CHAIN.own_realm].value == ("c", "b", "a")
    assert _reaching(chain_final, chain_inverses, chain_gamma0, same=_SAME_STRICTLY) == frozenset({(2, 1, 0)})
    # ... and the one survivor is reverse-insertion order, which is the accumulator's own LIFO:
    # a non-commutative key's order "has to be imposed from outside the effects" (line 1537)
    assert _reaching(chain_final, chain_inverses, chain_gamma0) == frozenset({(2, 1, 0)})


# --- Definition 44, eq. 41: the published outcome is what decides the division ---------------


def test_published_outcome_decides_commutativity(host: FakeHost) -> None:
    """Definition 44's own clause beyond Definition 42 - eq. 41, "neither one's transformations
    disturb the outcome the other yields" - and the paper's division at lines 1484-1500.

    `_FDS` carries `_SIZED_ALLOC`, which is `_ALLOC` **in every respect but `pr3`**: same
    forward map, same inverse, and the outcome is the position it allocated at. So clause (1)
    holds at `_FDS` exactly as it does at `_TAGS` - the test asserts that, which is what makes
    this an isolation of eq. 41 rather than another non-commutative key - and the key is
    nevertheless not commutative, because a foreign allocation changes what a further allocation
    yields. "Where the addresses are outcomes compared by equality, the outcome of a further
    allocation separates the two orders of allocation, and the key is not commutative."

    This is the standing design consequence too: `withholding an outcome its callers do not need
    can carry a key from one side of a division to the other` is a *choice an interface makes*,
    and `Key.commutative` is where the choice is recorded.
    """
    fiber = _fiber(host, _TAGS, _FDS)
    fds0 = _store_at(fiber, _FDS, frozenset())
    probes = (fds0, _bind(fds0, fiber, _FDS, frozenset({1})), _bind(fds0, fiber, _FDS, frozenset({1, 2})))

    one: _Iterator = (_Perform(_FDS, _SIZED_ALLOC, 1),)
    other: _Iterator = (_Perform(_FDS, _SIZED_ALLOC, 2),)

    # clause (1) holds: the forward maps and inverses are `_ALLOC`'s, which commute outright -
    # and at `==`, the strongest reading, so nothing here is carried by an equivalence
    mine, theirs = _generators(one, probes), _generators(other, probes)
    assert all(_commutes(f, g, probes, _SAME_STRICTLY) for f in mine for g in theirs)

    # eq. 41 fails: a foreign allocation moves the outcome a further allocation yields
    _plain_store, _plain_inverse, plain_outcome = one[0].run(fds0)
    _moved_store, _moved_inverse, moved_outcome = one[0].run(_forward_of(other[0])(fds0))
    assert plain_outcome == 0
    assert moved_outcome == 1
    assert not _yields_undisturbed(one, theirs, probes, _SAME_STRICTLY)

    # so the two are not independent, and clause (1) having held is what pins the reason on
    # eq. 41 rather than on the state algebra
    assert not _independent(one, other, probes, same=_SAME_STRICTLY)
    assert _is_commutative(_FDS_COEFFECT, _TAG_ARGS, probes) is False
    assert _FDS.commutative is False

    # withhold the outcome and nothing else - same forward map, same inverse, same probes, same
    # reading - and the identical pair **is** independent
    tags0 = _store_at(fiber, _TAGS, frozenset())
    tag_probes = tuple(_bind(tags0, fiber, _TAGS, probe[_FDS.own_realm].value) for probe in probes)
    assert _independent(
        (_Perform(_TAGS, _ALLOC, 1),),
        (_Perform(_TAGS, _ALLOC, 2),),
        tag_probes,
        same=_SAME_STRICTLY,
    )
    assert _is_commutative(_TAGS_COEFFECT, _TAG_ARGS, tag_probes) is True
    assert _TAGS.commutative is True


# --- Definition 44 up to ≃: reading commutation at `==` is the wrong reading ------------------


def test_commutativity_is_read_up_to_the_key_equivalence(host: FakeHost) -> None:
    """ "The commutation Definition 42 requires is read up to `≃` by Lemma 38 ... and reading it
    that way is what makes it attainable at all: two operations may leave values that `≃_k`
    identifies and still count as commuting" (paper lines 1443-1446).

    `_TAGS` is the case: `𝔐(a_Σ)` is generated by "add the tag" and "remove the tag" over
    **every** argument (Definition 44's `𝔐(a_Σ)`, and an operation is held independent of
    itself), and `add 1 ∘ remove 1` is not `remove 1 ∘ add 1` at `==`. No test over `𝒜_TAGS`
    observes the difference, so `≃_TAGS` relates them and the key is commutative. A suite that
    compared stores with `==` would reject the paper's own representative commutative key, which
    is why every comparison in this file goes through `calculus.store_equiv`.
    """
    fiber = _fiber(host, _TAGS)
    gamma0 = _store_at(fiber, _TAGS, frozenset())
    probes = (gamma0, _bind(gamma0, fiber, _TAGS, frozenset({1})))
    coeffect = _TAGS_COEFFECT

    # the two readings disagree, and only one of them agrees with the declared witness
    assert _is_commutative(coeffect, _TAG_ARGS, probes, same=_SAME_STRICTLY) is False
    assert _is_commutative(coeffect, _TAG_ARGS, probes, same=_SAME) is True
    assert _TAGS.commutative is True

    # the concrete witness of the disagreement: the two orders differ as tables ...
    stage = _Perform(_TAGS, _ALLOC, 1)
    add_one = _forward_of(stage)
    yielded = _yield_of(stage, gamma0)
    assert yielded is not None
    remove_one = yielded[0]
    forward_then_inverse = remove_one(add_one(gamma0))
    inverse_then_forward = add_one(remove_one(gamma0))
    assert forward_then_inverse != inverse_then_forward
    # ... and no test over 𝒜_TAGS tells them apart, which is what `≃_TAGS` says
    assert _SAME(forward_then_inverse, inverse_then_forward)
    assert not _SAME_STRICTLY(forward_then_inverse, inverse_then_forward)


# --- Theorem 45: operations at distinct keys are independent, unconditionally ---------------


def test_distinct_keys_commute(host: FakeHost) -> None:
    """Theorem 45: operations at distinct keys are independent, unconditionally - even when one
    of the two keys is **not** commutative on its own (`_CHAIN`), because confinement (eq. 31,
    paper lines 1079-1080) is what the proof actually uses: "every generator of `𝔐(a_Σ)` is of
    the form `σ ↦ σ[k ↦ u(σ(k))]` ... Two such maps commute, each reading and writing one key
    alone and the two keys differing."

    Both clauses, through `_independent`: clause (1) on the generators, and clause (2) as what
    the proof states it as - "what `a_Σ` yields at `σ`, inverse and outcome alike, is determined
    by `σ(k)`, which every generator of `𝔐(a'_Σ)` leaves as it stands". The clause-(2) check
    compares the two **yielded inverses as maps**, at one common probe: the previous version of
    this test applied each inverse at its *own* after-state and compared the results, which is
    Definition 8's witness and holds whether or not the two effects are independent.

    `_INCR` carries the `_ONLY1` side rather than another outcome-free operation, so eq. 41's
    outcome clause is non-trivial here: `_INCR`'s outcome is the value it read.
    """
    fiber = _fiber(host, _CHAIN, _ONLY1)
    gamma0 = _bind(_store_at(fiber, _CHAIN, ()), fiber, _ONLY1, 5)
    probes = (
        gamma0,
        _bind(gamma0, fiber, _CHAIN, ("mw",)),
        _bind(gamma0, fiber, _ONLY1, 11),
    )

    chain_stage = _Perform(_CHAIN, _INSERT_FRONT, "mw")
    other_stage = _Perform(_ONLY1, _INCR, 3)

    # the theorem, both clauses, at a key that is **not** commutative on its own
    assert _is_commutative(_CHAIN_COEFFECT, _CHAIN_ARGS, probes) is False
    assert _independent((chain_stage,), (other_stage,), probes)

    # clause (2) spelled out at the one place a weaker check would pass by accident: the inverse
    # and the outcome the chain stage yields are the same function and the same value whether or
    # not the foreign generator ran first
    foreign = _forward_of(other_stage)
    here = _yield_of(chain_stage, gamma0)
    there = _yield_of(chain_stage, foreign(gamma0))
    assert here is not None and there is not None
    assert here[1] == there[1]
    common = _bind(gamma0, fiber, _CHAIN, ("mw", "x"))
    assert _SAME(here[0](common), there[0](common))  # the two inverses agree **as maps**

    # ... and symmetrically, with an outcome that is not constant: `_INCR` yields the value it
    # read, which the chain stage leaves as it stands
    plain = _yield_of(other_stage, gamma0)
    disturbed = _yield_of(other_stage, _forward_of(chain_stage)(gamma0))
    assert plain is not None and disturbed is not None
    assert plain[1] == disturbed[1] == 5
    assert _SAME(plain[0](probes[2]), disturbed[0](probes[2]))

    # the same operation at the **same** key is a different matter, which is the point of
    # Theorem 45 being about distinct keys
    assert not _independent((chain_stage,), (_Perform(_CHAIN, _INSERT_FRONT, "other"),), probes)


# --- Theorem 47: disjointness + shared commutativity ⇒ independence of mediated iterators ---


def test_composability_of_mediated_iterators(host: FakeHost) -> None:
    """Theorem 47: `i1 ∈ ℑΣ^𝒜(S1, P1)` and `i2 ∈ ℑΣ^𝒜(S2, P2)` with `P1 ∩ S2 = P2 ∩ S1 = ∅`,
    every key at which operations of both occur commutative, are independent (Definition 42).

    The hypothesis is made **non-trivial**: `i1` carries a real **provision stage** (U3's
    `plan_set`/`plan_unset`, Definition 20's extension and its restriction), so `P1 = {_ONLY1}`
    rather than `∅`, and the disjointness `P1 ∩ S2 = ∅` is a fact about two different key sets
    instead of a vacuous intersection of two empty ones. The shared key is `_TAGS`, at which both
    allocate and whose commutativity Definition 46's witness supplies.

    The probe set deliberately includes a state where `_ONLY1` is **already bound**, so the
    provision stage is undefined there - which is the clause-(2) argument the proof runs at a
    provision stage: it "is defined at `σ` and `g(σ)` alike, its precondition reading the
    presence of `k`, which every generator of `𝔐(i2)` leaves as it stands" (lines 1520-1522).

    `test_mediated_disjointness_is_load_bearing` is the other half: what happens when the
    hypothesis fails.
    """
    fiber = _fiber(host, _TAGS, _ONLY1, _ONLY2)
    base = _bind(_store_at(fiber, _TAGS, frozenset()), fiber, _ONLY2, 0)

    i1: _Iterator = (_Provide(_ONLY1, 0, fiber), _Perform(_TAGS, _ALLOC, 1))
    i2: _Iterator = (_Perform(_TAGS, _ALLOC, 2), _Perform(_ONLY2, _INCR, 1))

    # the hypothesis, read off the two members' own key sets
    p1: frozenset[Key[Any, Any]] = frozenset({_ONLY1})
    s1: frozenset[Key[Any, Any]] = frozenset({_ONLY1, _TAGS})
    p2: frozenset[Key[Any, Any]] = frozenset()
    s2: frozenset[Key[Any, Any]] = frozenset({_TAGS, _ONLY2})
    assert not p1 & s2 and not p2 & s1
    shared = s1 & s2
    assert shared == frozenset({_TAGS})
    assert all(key.commutative for key in shared)

    probes = (
        base,
        _bind(base, fiber, _TAGS, frozenset({1, 2})),
        _bind(base, fiber, _ONLY1, 99),  # the provision stage is **undefined** here
    )
    # the probe that matters for the provision stage's clause (2)
    assert _yield_of(i1[0], probes[0]) is not None
    assert _yield_of(i1[0], probes[2]) is None

    # the conclusion, read at `==` so that the shared `_TAGS` side cannot be carried by
    # `≃_TAGS`'s being the total relation
    assert _independent(i1, i2, probes, same=_SAME_STRICTLY)

    # ... and Theorem 43 therefore extends to the family: every permutation of all four inverses
    # reaches `γ0`, whichever order the two iterators were interleaved in
    final_12, inverses_12 = _apply_in_order(i1 + i2, base)
    final_21, _inverses_21 = _apply_in_order(i2 + i1, base)
    assert final_12 == final_21
    assert final_12[_ONLY1.own_realm].value == 0
    assert final_12[_TAGS.own_realm].value == frozenset({1, 2})
    assert _reaching(final_12, inverses_12, base, same=_SAME_STRICTLY) == frozenset(permutations(range(4)))
    # ... and at raw `==` on the `Store` itself, which `store_equiv` cannot see: it compares the
    # key-to-value projection, so a binding that came back at a *different realm* or carrying a
    # different provider's `Impl` would pass it. This family's provision stage is the one place
    # that matters, `plan_unset`/`plan_set` being what withdrew and reinstalled the slot.
    for order in permutations(range(4)):
        assert _revert_in_order(final_12, inverses_12, order) == base


def test_mediated_disjointness_is_load_bearing(host: FakeHost) -> None:
    """Theorem 47's disjointness hypothesis, negated: when `P1 ∩ S2 ≠ ∅` - one member *provides*
    a key the other *operates at* - the two are **not** independent, so the hypothesis is
    carrying the conclusion rather than holding for free.

    The mechanism is Definition 20's own precondition. A provision stage's forward map installs
    `k` and the restriction it yields withdraws it, while an operation stage at `k` is defined
    only where `k ∈ dom(σ)` (eq. 31). So the provision's generators and the operation's do not
    commute: one order is defined and the other is not, which is a disagreement `≃` cannot
    forgive and which no amount of commutativity at `k` repairs.
    """
    fiber = _fiber(host, _ONLY1)
    empty = frozendict[Realm, Impl[Any]]()

    provider: _Iterator = (_Provide(_ONLY1, 0, fiber),)
    consumer: _Iterator = (_Perform(_ONLY1, _INCR, 1),)

    p1, s2 = frozenset({_ONLY1}), frozenset({_ONLY1})
    assert p1 & s2  # the hypothesis fails

    probes = (empty, _store_at(fiber, _ONLY1, 7))
    assert not _independent(provider, consumer, probes)

    # the witness, spelled out: the operation is undefined before the provision installs the key
    install = _forward_of(provider[0])
    operate = _forward_of(consumer[0])
    assert _at(operate, install(empty)) is not None
    assert _at(operate, empty) is None
    assert _at(install, _at(operate, empty)) is None

    # and the restriction the provision yields takes the key back out from under the operation
    yielded = _yield_of(provider[0], empty)
    assert yielded is not None
    withdraw = yielded[0]
    installed = install(empty)
    assert _at(operate, _at(withdraw, installed)) is None
    assert _at(withdraw, _at(operate, installed)) is not None
    assert not _commutes(operate, withdraw, (installed,), _SAME)


# --- Definition 46, negative: the witness is supplied, never checked ------------------------


def test_commutativity_witness_discriminates(host: FakeHost) -> None:
    """Definition 46, negative: the witness **discriminates** when it is run - `_is_commutative`
    accepts the fresh-handle table and rejects the ordered chain - but `Key.commutative` is a
    **declaration**, "supplied where the definition is written rather than checked where it is
    used" (paper line 1466), so nothing in the port consults it.

    What makes that concrete: a key mislabelled `commutative=True` over the very same
    `_INSERT_FRONT` operation behaves **identically** to correctly-labelled `_CHAIN` - the same
    permutation of the inverses survives and no other - so the flag is observationally inert.
    The test asserts the two surviving sets are equal rather than two counts being equal, which
    is what distinguishes "the flag is ignored" from "both happen to fail somewhere".
    """
    mislabelled: Key[tuple[str, ...]] = Key(
        "chain-mislabelled", commutative=True, eq=_indistinguishable_under((_INSERT_FRONT,), _CHAIN_ARGS)
    )
    fiber = _fiber(host, mislabelled, _CHAIN)

    def run(key: Key[tuple[str, ...], Any], /) -> tuple[frozenset[tuple[int, ...]], bool]:
        gamma0 = _store_at(fiber, key, ())
        probes = (
            gamma0,
            _bind(gamma0, fiber, key, ("a",)),
            _bind(gamma0, fiber, key, ("c", "b", "a")),
        )
        stages: _Iterator = tuple(_Perform(key, _INSERT_FRONT, item) for item in ("a", "b", "c"))
        final, inverses = _apply_in_order(stages, gamma0)
        return _reaching(final, inverses, gamma0), _is_commutative(
            Coeffect(key, (_INSERT_FRONT,)), _CHAIN_ARGS, probes
        )

    honest_orders, honest_verdict = run(_CHAIN)
    wrong_orders, wrong_verdict = run(mislabelled)

    # run, Definition 44 discriminates - and agrees with the honest declaration
    assert honest_verdict is False
    assert _CHAIN.commutative is False
    assert (
        _is_commutative(
            _TAGS_COEFFECT,
            _TAG_ARGS,
            (_store_at(fiber, _TAGS, frozenset()), _store_at(fiber, _TAGS, frozenset({1}))),
        )
        is True
    )
    assert _TAGS.commutative is True

    # declared, it is inert: the mislabelled key claims independence ...
    assert mislabelled.commutative is True
    # ... and behaves exactly as the key that claims none - same surviving permutation, no other
    assert wrong_orders == honest_orders == frozenset({(2, 1, 0)})
    # ... and Definition 44, run over its own operation set, rejects it in the same breath,
    # which is the discrepancy nothing in the port is in a position to notice
    assert wrong_verdict is False
    assert wrong_verdict != mislabelled.commutative
