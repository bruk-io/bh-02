"""Keys, realms and identities (DESIGN.md §1.2).

A key is `k : K` with its value space `𝒱_k` (Definition 19) and its metadata monoid `ℳ_k`
(Definition 26); a realm is `r : R` with `R ⊇ K` (Definition 24), an opaque atom no rule
computes, inspects or relates by anything but equality (§4.4, paper line 2930).

Two decisions this module carries, both load-bearing:

- **`Key` equality is by `name` alone.** That is §6.6's nominal linking ("a dependency link
  is established purely by key identity"), and it is what lets a loader entry name a key as
  a string. `metadata`, `view`, `eq`, `commutative` and `own_realm` are all `compare=False`.
- **`own_realm` is Definition 24's diagonal `ρ(k) = k`, created once at construction.** A
  key outside `dom(ρ)` therefore resolves to one stable object for the life of the process
  with no late memoisation: the dataclass is frozen and slotted, so there is no attribute to
  cache into, and a write through `object.__setattr__` inside `coeffects.realm_of` would make
  that function impure in a module the purity budget gives no entry. With the field,
  `realm_of` is the pure read `realms.get(key) or key.own_realm`. `__post_init__` **labels**
  it with the key's own name (DESIGN.md §9.5): the diagonal is the realm every un-isolated key
  resolves to, so an unlabelled one made the common case anonymous in every message §1.1's
  contract says must name it. The label is written on the realm already in the field, so the
  atom's identity — the only thing the rules relate it by — is untouched.

The two together have one consequence every composition must honour: the field is drawn per
*object* while equality is by `name`, so two separately-written `Key("db")` compare and hash
equal and still hold **distinct** realms. **One `Key` object per name, shared** — which
`Loader.keys` is what supplies — or two modules naming one key silently get two store slots.
`DESIGN.md` §1.2 records the alternative the paper's `R ⊇ K` licenses (the key used as its own
realm) and why wave 1 did not take it; `coeffects.realm_of` (U3) owns that choice.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

__all__ = [
    "Coeffect",
    "Key",
    "KeyEq",
    "Monoid",
    "NoTarget",
    "Operation",
    "Pair",
    "Realm",
    "Uid",
]

type Uid = int
"""`n : 𝔑` (Definition 49/50): an atom compared only by equality, drawn fresh and never
reused from a `Runtime`-instance counter (paper line 3274)."""


class Realm:
    """`r : R` (Definition 24): an opaque atom, the Python-native replacement for `Symbol()`.

    Identity equality and identity hashing, inherited from `object` — a string or UUID
    compared structurally would be a weaker guarantee than line 2930 asks for. `label` is for
    diagnostics only (OD-14) and never participates in equality.

    The `repr` carries the label **and** the identity, never the label alone: two realms may
    share a label (an entry isolating `db` locally and a shared realm named `db`, or one entry
    revised twice), and a message that rendered only the label would name them identically
    while the rules tell them apart by nothing but identity. `cordis.errors` renders a realm
    through this `repr` for that reason.
    """

    __slots__ = ("label",)

    def __init__(self, label: str = "", /) -> None:
        self.label = label

    def __repr__(self) -> str:
        labelled = f"{self.label} " if self.label else ""
        return f"<realm {labelled}#{id(self):x}>"


class Monoid[M](Protocol):
    """`(ℳ_k, ⊕_k, ε_k)` (Definition 26). The laws are the author's obligation, unchecked."""

    empty: M

    def merge(self, left: M, right: M, /) -> M:
        """`⊕_k`, right-biased where the two disagree (Definition 27, paper line 3175)."""
        ...


type KeyEq[V] = Callable[[V, V], bool]
"""`≃_k`, the equivalence Definition 29's operations induce on `𝒱_k` (paper line 1072).

Absent means `==`. Every §4.3 property is stated up to `≃_K` and lines 2416-2419 reject `==`
outright: "each binding is restored only up to what its key's equivalence forgets, so a
monotone allocator is not rewound, a heap's layout free does not restore"."""


@dataclass(frozen=True, slots=True)
class Key[V, M = None]:
    """`k : K` with its value space `𝒱_k` and its metadata monoid `ℳ_k`.

    `metadata`/`view` realize Definition 27's `σ(k)(d(k) ⊕_k ι(k))` at access time (OD-5);
    `eq` is `≃_k`; `commutative` is Definition 46's witness, declared by whoever provides the
    key and uncheckable by the port (a fresh-id table is `True`, an ordered chain `False`).
    """

    name: str
    metadata: Monoid[M] | None = field(default=None, compare=False)
    view: Callable[[V, M], V] | None = field(default=None, compare=False)
    eq: KeyEq[V] | None = field(default=None, compare=False)
    commutative: bool = field(default=False, compare=False)
    own_realm: Realm = field(default_factory=Realm, compare=False)

    def __post_init__(self) -> None:
        """Label the diagonal realm with the key's own name, when it carries none.

        `default_factory=Realm` draws `Realm("")`, and `Realm.__repr__` omits an empty label —
        so **every realm in the common, un-isolated case** rendered as a bare `<realm #10a4…>`
        and an `AlreadyProvided` or `ProvisionConflict` about such a key named a realm the
        reader could not identify, which is the one failure mode §1.2's labelled `repr` exists
        to prevent. Definition 24's `ρ(k) = k` says what the label should be: the key.

        It writes the label **on the realm already in the field** rather than replacing the
        field with `Realm(self.name)`. Equality here is identity (OD-14), so swapping the
        object would change what `coeffects.realm_of` answers for a realm a caller had handed
        in — and the mutation is confined to the object this `Key` was just given as its own
        diagonal, which nothing else can yet hold when the field came from the default factory.
        A realm passed in already labelled is left exactly as it is.
        """
        if not self.own_realm.label:
            self.own_realm.label = self.name


@dataclass(frozen=True, slots=True)
class Operation[V, X, B]:
    """`a ∈ 𝒜_k` typed exactly as eq. 30.

    `act : X_a → 𝒱_k ⇀ 𝒱_k × (𝒱_k ⇀ 𝒱_k) × B_a` — its first two constituents an effect
    function on `𝒱_k` witnessed as Definition 8 requires, its third an outcome.
    """

    name: str
    act: Callable[[X, V], tuple[V, Callable[[V], V], B]]


@dataclass(frozen=True, slots=True)
class Coeffect[V]:
    """The pair `(𝒱_k, 𝒜_k)` of Definition 29, completed by `Key.commutative`.

    Shipped because Definitions 42/44/46 and Theorems 43/45/47 are stated over `𝒜_k`:
    without an `Operation` type the independence suite has nothing to run on and
    `commutative` is a witness with nothing to witness.
    """

    key: Key[V, Any]
    operations: tuple[Operation[V, Any, Any], ...]


type Pair = tuple[Key[Any, Any], Realm]
"""`(k, r) ∈ K × R`: the key space the realm extension reads the calculus at (§4.4)."""

NoTarget = sentinel("NoTarget")
"""⊥ of Definition 53.

**Tested with `is`, never in a `match` case** (a bare name there is a capture pattern), and
never by truthiness: `inject = {}` yields the target `frozendict()`, which is falsy but is a
real target, and a component with no dependencies is exactly the common case a truthiness
test breaks (R-D)."""
