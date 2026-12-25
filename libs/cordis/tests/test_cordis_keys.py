"""Keys, realms and identities (DESIGN.md §1.2), plus U1's own acceptance claims.

`Key` equality by name, `Realm` identity, `Monoid`, `KeyEq`'s default, `Operation`/`Coeffect`
shapes, and `NoTarget`'s distinctness from `frozendict()`.

**Three things outside the design's row for this file are asserted here, deliberately**, because
§4's 21-file list has neither a `test_cordis_model.py` nor a `test_cordis_errors.py` and
inventing one would break both "every test file the design names" and the unique-prefix rule:

- `FiberState`'s four members and the absence of a fifth (§1.2b, R-G);
- `cordis.__all__` resolving — U1's "`import cordis` succeeds" acceptance, which is the one
  claim whose failure would break `from cordis import X` in every later wave at once;
- `cordis.errors` (§1.1), U1's only other module written in full: the hierarchy, the carried
  fields, and that each message names the key, the fiber or the state, and the next step.

Unit tests: no I/O, no runtime, no task.
"""

import copy
import pickle
from dataclasses import FrozenInstanceError, dataclass, fields
from typing import Any

import pytest

import cordis
from cordis import (
    AlreadyProvided,
    Coeffect,
    CordisError,
    DeadContext,
    FiberState,
    InactiveAccess,
    Key,
    Monoid,
    NoTarget,
    Operation,
    ProvisionConflict,
    Realm,
    RecoveryFailed,
    ReentrantDispose,
    UndeclaredAccess,
    UndeclaredProvision,
    UnknownKey,
)
from cordis.coeffects import satisfies
from cordis.errors import NotProvided, NotTotal


class _Sum:
    """A `Monoid[int]`: the metadata monoid of Definition 26, laws the author's to keep."""

    empty = 0

    def merge(self, left: int, right: int, /) -> int:
        return left + right


def _upper(value: str, metadata: int, /) -> str:
    """A `Key.view`: `σ(k)(d(k) ⊕_k ι(k))` at access time (OD-5)."""
    return value.upper() * metadata


def _same_length(left: str, right: str, /) -> bool:
    """A `KeyEq[str]`: `≃_k` forgetting everything but length."""
    return len(left) == len(right)


# --- Key: nominal identity (§6.6's "a dependency link is established purely by key identity")


def test_key_equality_is_by_name_alone() -> None:
    plain: Key[str, int] = Key("db")
    decorated: Key[str, int] = Key("db", metadata=_Sum(), view=_upper, eq=_same_length, commutative=True)
    assert plain == decorated


def test_key_hash_is_by_name_alone() -> None:
    """What makes `frozendict[Key, ...]` behave as every table in `model` assumes."""
    plain: Key[str, int] = Key("db")
    decorated: Key[str, int] = Key("db", metadata=_Sum(), view=_upper)
    assert hash(plain) == hash(decorated)
    assert frozendict({plain: "postgres"})[decorated] == "postgres"


def test_keys_of_different_names_differ() -> None:
    assert Key("db") != Key("cache")


def test_a_key_never_equals_its_own_name() -> None:
    """Nominal linking is by `Key` identity, not by the string a configuration file writes.

    An `Entry`'s `isolate`/`intercept` name keys as strings and `composition.resolve_names` is
    what maps them (§1.11); a `Key` that compared equal to its own name would let a string slip
    into a `Realms`/`View` table and resolve against nothing.
    """
    key: Key[str] = Key("db")
    name: object = "db"
    assert key != name
    assert name != key
    table: frozendict[Any, int] = frozendict({key: 1})
    assert table.get("db") is None


def test_key_is_frozen() -> None:
    """Lemma 59(5): a fiber's `d_n` is written once with its entry and never again."""
    key: Key[str] = Key("db")
    with pytest.raises(FrozenInstanceError):
        key.name = "cache"  # type: ignore[misc]


def test_key_declares_no_equivalence_by_default() -> None:
    """`eq` absent means `==` (paper line 1072), so the default is a declared absence."""
    assert Key("db").eq is None


def test_key_equivalence_is_the_declared_one() -> None:
    key: Key[str] = Key("db", eq=_same_length)
    assert key.eq is not None
    assert key.eq("abc", "xyz")
    assert not key.eq("abc", "wxyz")


def test_key_view_applies_its_metadata() -> None:
    """The `view`/`metadata` pair realizes Definition 27 at access time."""
    key: Key[str, int] = Key("db", metadata=_Sum(), view=_upper)
    assert key.view is not None
    assert key.view("ab", 2) == "ABAB"


def test_key_commutativity_is_declared_not_inferred() -> None:
    """Definition 46's witness: a fresh-id table is `True`, an ordered chain `False`."""
    assert not Key("chain").commutative
    assert Key("ids", commutative=True).commutative


# --- Realm: an opaque atom (§4.4 line 2930)


def test_realm_equality_is_identity() -> None:
    """No rule computes a realm, inspects its structure, or relates two by anything but equality."""
    assert Realm("db") != Realm("db")


def test_a_realm_equals_itself() -> None:
    realm = Realm("db")
    assert realm == realm
    assert frozendict({realm: "slot"})[realm] == "slot"


def test_realm_label_does_not_participate_in_equality() -> None:
    """OD-14: the label is for `explain()` and error messages only."""
    assert Realm() != Realm("db")


def test_realm_hashing_is_identity_hashing() -> None:
    """A label that never participates cannot weaken line 2930's atom discipline."""
    realm = Realm("db")
    assert hash(realm) == object.__hash__(realm)


def test_realm_label_is_readable_for_diagnostics() -> None:
    assert "db" in repr(Realm("db"))


def test_two_realms_sharing_a_label_are_told_apart_in_diagnostics() -> None:
    """The label is a hint, the identity is the realm — so the `repr` carries both.

    One entry isolating `db` locally and a shared realm named `db` are two atoms the rules
    relate by nothing but equality, and a message rendering the label alone would name them
    identically. `cordis.errors` renders a realm through this `repr`.
    """
    assert repr(Realm("db")) != repr(Realm("db"))
    assert "db" in repr(Realm("db"))
    assert repr(Realm()) != repr(Realm())


# --- Definition 24's diagonal `ρ(k) = k`


def test_key_own_realm_is_one_stable_object() -> None:
    """`coeffects.realm_of` is then a pure read, with no cache written into a frozen dataclass."""
    key: Key[str] = Key("db")
    assert key.own_realm is key.own_realm


def test_the_diagonal_realm_carries_the_keys_own_name() -> None:
    """Definition 24's `ρ(k) = k` labelled as what it is, so §1.2's `repr` contract holds here.

    Regression: `field(default_factory=Realm)` drew `Realm("")` and `Realm.__repr__` omits an
    empty label, so **every realm in the common, un-isolated case** rendered as a bare
    `<realm #10a4f6fb0>` — and an `AlreadyProvided` or `ProvisionConflict` about such a key
    named a realm the reader could not identify, which is the one failure mode the labelled
    `repr` exists to prevent (§1.1's message contract, §1.2's "carries the label **and** the
    identity, never the label alone").

    The identity half is asserted beside it: labelling the diagonal must not make two
    separately-written `Key("db")` share a realm, which is what `Loader.keys` exists to
    prevent and what `test_key_collision_is_real` reads forward.
    """
    key: Key[str] = Key("db")
    assert key.own_realm.label == "db"
    assert "db" in repr(key.own_realm)
    assert repr(key.own_realm) != "<realm db>"  # the identity is still there
    twin: Key[str] = Key("db")
    assert twin.own_realm is not key.own_realm
    assert twin.own_realm != key.own_realm  # labelled alike, told apart by identity


def test_a_realm_handed_in_already_labelled_is_left_alone() -> None:
    """The diagonal is only *named*, never replaced: equality here is identity (OD-14).

    A `Key` built on a realm a caller already holds must keep that exact atom, or
    `coeffects.realm_of` would answer a different object than the caller resolves against.
    """
    mine = Realm("shared-db")
    key: Key[str] = Key("db", own_realm=mine)
    assert key.own_realm is mine
    assert key.own_realm.label == "shared-db"


def test_key_collision_is_real() -> None:
    """**§6.6, negative** (paper lines 3882-3887): nothing here prevents a key collision.

    "Two independently developed providers may use the same key name `k` to denote entirely
    unrelated interfaces. Since key identity alone establishes the link, a consumer expecting
    one provider's interface will accept the other's value without any compatibility check."

    That is a property of the port, not an accident of it: §6.6's own three mitigations are all
    outside the core, X-6 (key namespacing `K × P`) is explicitly "not recommended now" and
    X-5 (a structural contract at commit time) is unbuilt — so the honest thing is a test that
    *states* the gap rather than a suite that is silent about it.

    Three claims, which together are the whole of "the model does not prevent it":

    1. the link is nominal — two separately written declarations of `"db"` are **one key**,
       whatever each one's `V`;
    2. `σ ⊧ d` (eq. 22) is `k ∈ dom(σ)` and reads nothing whatsoever about the value, so a
       provider of the wrong interface satisfies the consumer exactly as the right one does;
    3. `Key` carries no namespace, no version and no contract to discriminate on — which is
       what makes (2) unfixable without X-5 or X-6.
    """
    # (1) Two components written in two packages, neither aware of the other, each naming
    # `"db"` for its own interface: theirs a DSN (`Key[str]` where they wrote it), ours a live
    # socket count (`Key[int]` where we wrote it).
    #
    # Both are annotated `Key[Any]` here, and that is the paper's own framing rather than a
    # weakened test: "the type family `𝒱_k` ensures type-level agreement **within a single
    # compilation unit**, but this guarantee breaks down when components are developed and
    # built independently" (line 3873). Written as `Key[str]` and `Key[int]` in one file, mypy
    # refuses the comparison below outright — which is that in-unit guarantee doing its job and
    # is exactly what the two packages do not have. Across units each side sees only its own
    # annotation, so `Any` is what the other side's key is to it.
    theirs: Key[Any] = Key("db")
    ours: Key[Any] = Key("db")
    assert theirs == ours
    assert hash(theirs) == hash(ours)
    assert frozenset({theirs, ours}) == frozenset({theirs})
    # Their realms are nonetheless distinct objects, which is the *other* half of §1.2's
    # consequence and why one `Key` object per name must be shared (`Loader.keys`). A
    # composition that shares it is the case §6.6 is about, so that is what (2) reads.
    assert theirs.own_realm is not ours.own_realm

    # (2) One shared key, one realm — and satisfaction that cannot tell the interfaces apart.
    shared: Key[Any] = Key("db")
    declared = frozenset({(shared, shared.own_realm)})
    assert satisfies(declared, declared)
    # The same pair satisfies whichever value sits behind it: `satisfies` is a membership test
    # over `(key, realm)` pairs and is handed no value at all.
    assert satisfies(frozenset({(ours, ours.own_realm)}), frozenset({(theirs, ours.own_realm)}))

    # (3) Nothing on a `Key` could discriminate: no package, no version, no contract.
    carried = {entry.name for entry in fields(Key)}
    assert carried == {"name", "metadata", "view", "eq", "commutative", "own_realm"}
    assert not hasattr(shared, "package")
    assert not hasattr(shared, "version")


def test_own_realm_is_excluded_from_comparison() -> None:
    """Two equal keys are equal *despite* holding different realm atoms.

    That is the documented consequence of making the diagonal a construction-time field: a
    composition must share one `Key` object per name, which is what `Loader.keys` hands out.
    """
    first: Key[str] = Key("db")
    second: Key[str] = Key("db")
    assert first == second
    assert first.own_realm is not second.own_realm


# --- Definition 26's monoid, Definition 29's operations


def test_monoid_shape_is_an_empty_and_a_merge() -> None:
    monoid: Monoid[int] = _Sum()
    assert monoid.empty == 0
    assert monoid.merge(2, 3) == 5


def test_operation_is_typed_as_equation_30() -> None:
    """`a : X_a → 𝒱_k ⇀ 𝒱_k × (𝒱_k ⇀ 𝒱_k) × B_a` — a value, an inverse, an outcome."""

    def push(arg: str, value: tuple[str, ...]) -> tuple[tuple[str, ...], Any, int]:
        grown = (*value, arg)
        return grown, lambda _: value, len(grown)

    op: Operation[tuple[str, ...], str, int] = Operation("push", push)
    grown, inverse, outcome = op.act("b", ("a",))
    assert grown == ("a", "b")
    assert outcome == 2
    assert inverse(grown) == ("a",)


def test_coeffect_pairs_a_key_with_its_operations() -> None:
    """Definition 29's `(𝒱_k, 𝒜_k)`, completed by `Key.commutative` as the third constituent."""
    key: Key[tuple[str, ...]] = Key("log", commutative=False)
    op: Operation[tuple[str, ...], str, int] = Operation(
        "push", lambda arg, value: ((*value, arg), lambda _: value, len(value) + 1)
    )
    coeffect = Coeffect(key, (op,))
    assert coeffect.key is key
    assert coeffect.operations == (op,)


# --- R-D: ⊥ is a sentinel, never a falsy map


def test_no_target_is_the_same_object_everywhere() -> None:
    """Every ⊥ test is `is NoTarget`, so there must be exactly one object to be.

    `cordis.keys` declares it, `cordis` re-exports it and `cordis.model` types
    `Target | NoTarget` against it; two objects would make `is` false across a module boundary
    and every ⊥ comparison in the port silently wrong.
    """
    assert cordis.NoTarget is cordis.keys.NoTarget
    assert repr(NoTarget) == "NoTarget"


def test_no_target_survives_being_copied() -> None:
    """A state value carried through `copy`/`pickle` keeps its ⊥, which `is` depends on.

    `calculus`/`trace` pass immutable `State` values around and a random-history suite may
    well copy one; a sentinel that came back as a distinct object would turn ⊥ into a target
    that equals nothing.
    """
    assert copy.copy(NoTarget) is NoTarget
    assert copy.deepcopy((NoTarget, {"a": NoTarget}))[0] is NoTarget
    assert pickle.loads(pickle.dumps(NoTarget)) is NoTarget


def test_no_target_is_not_an_empty_map() -> None:
    """A component with no dependencies has the target `frozendict()` — falsy, but a real target.

    Every ⊥ test is therefore `is NoTarget`, and that is exactly the case a truthiness test
    breaks.
    """
    empty_target: object = frozendict()
    assert empty_target is not NoTarget
    assert not empty_target


def test_no_target_is_truthy_so_a_bare_check_cannot_stand_in() -> None:
    """Pins why the discipline is `is`: ⊥ and an empty target have *opposite* truthiness."""
    assert bool(NoTarget)
    assert not bool(frozendict())


# --- R-G: the lifecycle tag has exactly four members


def test_fiber_state_has_exactly_four_members() -> None:
    """Definition 49 eq. 43 has four constructors; `FAILED` is `inspection`'s derived label."""
    assert [member.name for member in FiberState] == ["INACTIVE", "LOADING", "ACTIVE", "UNLOADING"]


def test_fiber_state_has_no_failed_member() -> None:
    """A fifth member parallel to INACTIVE would make a failed fiber unremovable (O-Remove)."""
    assert "FAILED" not in FiberState.__members__


# --- U1's acceptance: `import cordis` succeeds, and every advertised name is reachable


def test_every_name_in_all_is_reachable() -> None:
    """`cordis/__init__.py` re-exports and defines nothing (`init-reexport-only`).

    A name in `__all__` with no import behind it is a `from cordis import X` that fails for
    every later wave at once, and nothing else in the suite would catch it.
    """
    assert cordis.__all__, "the public namespace is not empty"
    missing = [name for name in cordis.__all__ if not hasattr(cordis, name)]
    assert missing == []


def test_all_is_sorted_and_free_of_duplicates() -> None:
    """One entry per name, in one order, so a later wave's addition has an obvious place."""
    names = list(cordis.__all__)
    assert names == sorted(names)
    assert len(names) == len(set(names))


def test_the_two_unraised_preconditions_are_not_public_api() -> None:
    """`NotProvided` and `NotTotal` are declarations, not part of the namespace (§1.1, §8).

    `Context.get` never fails and X-4 is not built this phase, so neither is raised anywhere;
    they are reachable as `cordis.errors` names and are named in the gate's
    `over-exposed-module-symbol` allow list with that reason.
    """
    assert "NotProvided" not in cordis.__all__
    assert "NotTotal" not in cordis.__all__
    assert issubclass(NotProvided, CordisError)
    assert issubclass(NotTotal, CordisError)


# --- §1.1: the exception hierarchy, and the message convention


@dataclass(frozen=True, slots=True)
class _Entry:
    """An `Entry`-shaped record: what `composition.resolve_names` hands `UnknownKey` (§1.11)."""

    id: str
    url: str


class _Fiber:
    """A fiber-shaped record: `uid` and `name` are what a message renders (§1.1's model)."""

    uid = 7
    name = "postgres"


def test_every_error_but_the_group_is_a_cordis_error() -> None:
    """One base to catch, so a host can tell cordis's refusals from a component's own."""
    for error in (
        AlreadyProvided,
        DeadContext,
        InactiveAccess,
        NotProvided,
        NotTotal,
        ProvisionConflict,
        ReentrantDispose,
        UndeclaredAccess,
        UndeclaredProvision,
        UnknownKey,
    ):
        assert issubclass(error, CordisError)
        assert issubclass(error, Exception)


def test_recovery_failed_is_a_base_exception_group_and_not_a_cordis_error() -> None:
    """§1.1: deriving from `CordisError` would re-impose `Exception` on the group's members.

    `lifo` groups whatever the inverses raised, which may include a `BaseException`, so the
    group may not be an `Exception` subclass — and the cost, stated in the design, is that the
    one site that catches it catches it by name.
    """
    assert issubclass(RecoveryFailed, BaseExceptionGroup)
    assert not issubclass(RecoveryFailed, CordisError)
    assert not issubclass(RecoveryFailed, Exception)
    group = RecoveryFailed("two inverses raised", [ValueError("a"), KeyboardInterrupt()])
    assert [type(exc) for exc in group.exceptions] == [ValueError, KeyboardInterrupt]


def test_recovery_failed_keeps_its_type_through_subgroup_and_split() -> None:
    """`derive` is why `except RecoveryFailed` still matches what `split` hands back."""
    group = RecoveryFailed("two inverses raised", [ValueError("a"), KeyboardInterrupt()])
    matched, rest = group.split(ValueError)
    assert isinstance(matched, RecoveryFailed)
    assert isinstance(rest, RecoveryFailed)
    assert [type(exc) for exc in matched.exceptions] == [ValueError]
    assert [type(exc) for exc in rest.exceptions] == [KeyboardInterrupt]
    narrowed = group.subgroup(KeyboardInterrupt)
    assert isinstance(narrowed, RecoveryFailed)
    assert narrowed.message == "two inverses raised"


def test_an_error_carries_its_fields() -> None:
    """The fields §1.1 lists are what a caller reads; the message is for whoever reads a log."""
    key: Key[str] = Key("db")
    realm = Realm("shared-db")
    fiber = _Fiber()
    refused = AlreadyProvided(key, realm, fiber)
    assert (refused.key, refused.realm, refused.provider) == (key, realm, fiber)
    conflict = ProvisionConflict(key, realm, fiber, fiber)
    assert (conflict.key, conflict.realm, conflict.holder, conflict.claimant) == (key, realm, fiber, fiber)
    dead = DeadContext(fiber, FiberState.UNLOADING)
    assert (dead.fiber, dead.state) == (fiber, FiberState.UNLOADING)
    unknown = UnknownKey("db", _Entry("postgres", "cordis.tests:pg"))
    assert unknown.name == "db"
    assert unknown.entry == _Entry("postgres", "cordis.tests:pg")
    assert ReentrantDispose("start_worker").label == "start_worker"


def test_a_message_names_the_key_the_fiber_and_the_next_step() -> None:
    """The repository convention, with §1.1's own model message as the shape."""
    message = str(AlreadyProvided(Key("db"), Realm("shared-db"), _Fiber()))
    assert "'db'" in message
    assert "shared-db" in message
    assert "#7" in message and "postgres" in message
    assert "ctx.isolate" in message


def test_a_message_identifies_an_unlabelled_realm() -> None:
    """Regression: a realm with no label at all must still be identifiable in a message.

    A renderer that printed the label alone produced "is already provided in realm " — a
    message naming no realm at all. `Key.own_realm` is no longer such a realm (it carries the
    key's own name, `test_the_diagonal_realm_carries_the_keys_own_name`), but a `Realm()` a
    host builds for itself still is, and the `repr` is what has to carry the identity.
    """
    key: Key[str] = Key("db")
    anonymous = Realm()
    message = str(AlreadyProvided(key, anonymous, _Fiber()))
    assert "realm  " not in message
    assert repr(anonymous) in message
    # And the diagonal, which every un-isolated key resolves to, now names itself as well.
    diagonal = str(AlreadyProvided(key, key.own_realm, _Fiber()))
    assert "db" in diagonal
    assert repr(key.own_realm) in diagonal


def test_a_reentrant_dispose_renders_an_absent_label() -> None:
    """`engine.arm`'s `label` is `str | None` (§1.9), so this error's is too.

    §2.1 prints `raise ReentrantDispose(label)` with no coalescing. While the field was a
    non-optional `str` that line was a strict-mypy error and `arm` had to substitute a
    placeholder label, which put a name of the engine's invention into the one message whose
    job is to name the component. Both spellings must render.
    """
    labelled = str(ReentrantDispose("start_worker"))
    assert "'start_worker'" in labelled
    unlabelled = str(ReentrantDispose(None))
    assert "None" not in unlabelled
    assert "unlabelled effect" in unlabelled
    for message in (labelled, unlabelled):
        assert "inside its own callback" in message
        assert "another task" in message
    assert ReentrantDispose(None).label is None


def test_a_message_names_the_entry_by_its_id() -> None:
    """U5's acceptance is that a typo in an entry's `isolate` names the entry (§1.11)."""
    message = str(UnknownKey("datbase", _Entry("postgres", "cordis.tests:pg")))
    assert "'postgres'" in message
    assert "'datbase'" in message
    assert "Fix the name" in message


def test_a_dead_context_message_names_the_state() -> None:
    """OD-7's refusal is only actionable if it says which state refused it."""
    assert "UNLOADING" in str(DeadContext(_Fiber(), FiberState.UNLOADING))
    assert "INACTIVE" in str(DeadContext(_Fiber(), FiberState.INACTIVE))


def test_the_access_refusals_name_the_remedy() -> None:
    """Algorithm 6 Lines 5-6 are author errors, so each says what to write instead."""
    key: Key[str] = Key("db")
    inactive = str(InactiveAccess(key, _Fiber()))
    undeclared = str(UndeclaredAccess(key, _Fiber()))
    unprovided = str(UndeclaredProvision(key, _Fiber()))
    assert "'db'" in inactive and "effect function" in inactive
    assert "`inject`" in undeclared
    assert "`provide`" in unprovided
