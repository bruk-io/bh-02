"""Entries and reconciliation, pure (DESIGN.md §1.11; paper §5.2.1, Definition 81).

A public path under the root gate, so this is what an operator imports. `group` and `include`
live in `loader.py`, not here: both call `ctx.use` (paper line 3386), which would make this
module impure and would split one file across two work units. This module stays pure and
importable by `modules.py`.

Two records the design names only inside a signature are declared here with the fields they
need, since U1 owns every declaration later units annotate against: `Splice` (what Algorithm 7
Lines 10-14 decide) and `ChildChange` (what the keyed child diff of lines 3419-3422 returns).

**`ρ(k)` is read through `coeffects.realm_of` and nowhere else.** Definition 24's default
(`k ∉ dom(ρ) ⇒ ρ(k) = k`, realized as `key.own_realm` per §1.2) is one line, and while
`coeffects` was still a stub this module carried a local copy of it. Two copies of the
diagonal is the one duplication that cannot be allowed to stand: `realm_of` owns the choice
between the field-based diagonal and the paper-literal `R ⊇ K` reading (§1.4, U3's), and a
second site would make `plan_isolation`'s `Δ` and `Runtime.notify`'s realm test disagree the
moment that choice moved. The §3.1 row for `composition` names `coeffects` for this.

Two contracts the design states only in prose are written down where they are implemented,
because a caller cannot infer either from a signature: `plan_isolation`'s docstring gives the
write-then-read order Algorithm 7 Lines 6-7 require of whoever drives it, and the on-disk tree
format `format_tree`/`parse_tree` agree on — a shape §1.11 leaves open — is defined above
`format_tree`, with every field checked on the way back in.
"""

import json
from collections.abc import Callable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any, Literal

from cordis.coeffects import realm_of
from cordis.errors import UnknownKey
from cordis.keys import Key, Realm
from cordis.model import Candidate, NotifyTest, Realms, Store

__all__ = [
    "Change",
    "ChildChange",
    "Entry",
    "IsolationPatch",
    "NoProvider",
    "RealmMove",
    "Splice",
    "Tree",
    "affected",
    "applied_after",
    "format_tree",
    "parse_tree",
    "plan_isolation",
    "plan_splice",
    "realms_for",
    "reconcile_children",
    "reconcile_entry",
    "resolve_names",
    "tree_from_data",
]

Change = Literal["rebuild", "realms", "metadata", "config", "enable", "disable"]
"""§5.2.1's five-way per-field dispatch, as outcomes.

**Every member has exactly one named `Loader` member that applies it**: `rebuild` → `revise`,
`realms` → `patch_isolation`, `metadata` → `apply_metadata`, `config` → `apply_config`,
`disable` → `disable`, `enable` → `enable`. A `Change` with no consumer would be a branch of
the paper's dispatch the port does not implement."""

NoProvider = sentinel("NoProvider")
"""**`d₂`'s absent value.**

Algorithm 7 Line 7 dereferences `store[ρ(k)].fiber.ctx[δ_k]`, but Line 12's own guard
(`store[s₁] and not store[s₂]`) shows an **unbound old slot is an expected case** — and then
there is no provider to read a tag off at all. Tested with `is`, never in a `match` case."""


@dataclass(frozen=True, slots=True)
class Entry:
    """**Definition 81**, all six fields.

    `isolate` is **per key** (OD-8): paper line 3427 — "the `isolate` field selects between two
    scoping rules per key"; `True` → a local realm tagged by the entry's `id`, a string → a
    global realm shared by every entry naming it.
    """

    id: str
    url: str
    isolate: frozendict[str, bool | str] = field(default_factory=frozendict)
    intercept: frozendict[str, Any] = field(default_factory=frozendict)
    config: Any = None
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class Tree:
    """The configuration tree (paper line 3381)."""

    entries: tuple[Entry, ...]
    children: frozendict[str, Tree]


@dataclass(frozen=True, slots=True)
class ChildChange:
    """One element of the keyed diff over child ids (paper lines 3419-3422).

    `kind` is create / remove / update; an update carries `reconcile_entry`'s own dispatch in
    `changes`, so group reconciliation and entry update recurse together. The design names the
    type without fixing its fields; these are what the recursion needs.
    """

    kind: Literal["create", "remove", "update"]
    id: str
    old: Entry | None = None
    new: Entry | None = None
    changes: tuple[Change, ...] = ()


@dataclass(frozen=True, slots=True)
class RealmMove:
    """`(s₁, s₂, d₁, d₂)` of Algorithm 7 Lines 7/11."""

    old: Realm
    new: Realm
    entry_tag: object
    provider_tag: object | NoProvider


@dataclass(frozen=True, slots=True)
class IsolationPatch:
    """Algorithm 7 Lines 4-7's decided plan: `Δ = {k | ρ(k) ≠ ρ'(k)}` and its per-key moves."""

    delta: frozenset[Key[Any, Any]]
    diff: frozendict[Key[Any, Any], RealmMove]


@dataclass(frozen=True, slots=True)
class Splice:
    """One binding Algorithm 7 Lines 10-14 moves, from the old realm slot to the new one.

    The design names the type only in `plan_splice`'s return; the decision is over realms, and
    the `Impl` moved is read off the live store when the splice is applied, which is what keeps
    the plan pure and the splice a single await-free read-modify-write.
    """

    key: Key[Any, Any]
    old: Realm
    new: Realm


def _by_name(key: Key[Any, Any], /) -> str:
    """A sort key for a set of `Key`s, so what this module returns is ordered the same way
    twice. `Key` equality and hashing are by `name` alone (§1.2), which makes the name a total
    order on any set of keys; a `frozenset`'s own iteration order is a string hash's, and
    therefore varies between processes."""
    return key.name


def reconcile_entry(old: Entry, new: Entry, /) -> tuple[Change, ...]:
    """The five-way per-field dispatch (paper lines 3413-3423), in the paper's own order.

    `id`/`url` → `rebuild`; `isolate` → `realms`; `intercept` → `metadata`; `config` →
    `config`; `disabled` → `enable`/`disable`. `rebuild` short-circuits the rest.
    """
    if old.id != new.id or old.url != new.url:
        return ("rebuild",)
    changes: list[Change] = []
    if old.isolate != new.isolate:
        changes.append("realms")
    if old.intercept != new.intercept:
        changes.append("metadata")
    if old.config != new.config:
        changes.append("config")
    if old.disabled != new.disabled:
        changes.append("disable" if new.disabled else "enable")
    return tuple(changes)


def applied_after(
    planned: Mapping[str, tuple[Entry, ...]],
    applied: Mapping[str, tuple[Entry, ...]],
    held: Mapping[str, Entry],
    /,
) -> dict[str, tuple[Entry, ...]]:
    """**What a reconciliation round actually applied**, which a round that raised part way
    through is not the plan (§11).

    `Loader.apply` is explicitly not transactional — §5.2.1 claims only Theorem 80's endpoint —
    so the record of "the tree this loader is at" must say what the round *did*, not what it
    meant to do. Writing the whole plan after a partial round, or leaving the previous tree in
    place, both leave that record naming entries the loader does not hold and omitting entries
    it does; from either state the next round diffs against a fiction, and the configuration
    the endpoint is stated at becomes unreachable through `apply` in both directions — a
    survivor of a half-done create is re-diffed as a create and refused as a duplicate id for
    ever, while an entry whose `revise` dropped its record and never replaced it is re-diffed as
    an update against a record that is not there.

    So this is computed against reality after every round, failed or not. `held` is **the entry
    value the loader holds a record at**, per id — `_Record.entry`, which each member writes once
    it has done the work that realizes it. The rules:

    - a **planned** entry the loader holds a record for counts as applied **at the record's
      value, not at the planned one**: an entry whose own arm of the round never finished is
      still held at the value it was realized with, so the next round diffs that edit again and
      re-dispatches it (§11.8). The two values agree for every arm that completed;
    - a planned entry with no record counts as applied when it is `disabled` — line 3423 skips a
      disabled entry at creation, so it declares no fiber and holds no record while still being
      part of the applied tree, which is what lets the next round diff its `enable`;
    - a planned entry with neither is **dropped**, so the next round diffs it as a *creation*
      and instantiates it afresh — the one edit that brings back an entry a failed revision
      destroyed;
    - an entry the plan **dropped** but whose record is still held is kept, at the record's
      value, so the next round diffs its removal again — a retraction that raised or was
      cancelled part way (a realm it cannot release yet, an interrupted `await fiber`) is
      retried rather than forgotten.

    Reading the record's **value** rather than its id alone is what makes a *cancelled* round
    recoverable (§11.8). Id presence answers "did this round apply this edit?" only for a
    creation or a removal; for an update the id is held before and after, so a round interrupted
    between an entry's retraction and its re-instantiation recorded the **new** value as applied
    and every later round diffed the identical tree as unchanged — the composition down, nothing
    issued, and `apply` returning normally. The asymmetry was visible from the other side too:
    the same rule kept a *dropped* entry at its old value, so a cancelled removal was retried
    while a cancelled update was not.

    A path whose list comes out empty is dropped from the mapping rather than kept as `()`, so
    the result compares equal to `_flatten`'s own output for a round that applied cleanly and
    nothing else needs to know a path was ever named. Entries a group or an `include` grafted
    are in `held` and in neither mapping, and are untouched here: their record is the group's to
    keep, and the group entry itself is what the tree names.
    """
    found: dict[str, tuple[Entry, ...]] = {}
    for path in sorted(frozenset(planned) | frozenset(applied)):
        wanted = planned.get(path, ())
        named = frozenset(entry.id for entry in wanted)
        row = [held.get(entry.id, entry) for entry in wanted if entry.disabled or entry.id in held]
        row.extend(
            held[entry.id] for entry in applied.get(path, ()) if entry.id not in named and entry.id in held
        )
        if row:
            found[path] = tuple(row)
    return found


def reconcile_children(old: tuple[Entry, ...], new: tuple[Entry, ...], /) -> tuple[ChildChange, ...]:
    """The keyed diff over child ids a `group` entry's `config` update is.

    Keyed by `id`, so a reordered list with no field changed yields nothing at all, and an
    updated surviving child carries `reconcile_entry`'s own dispatch — which is what makes
    group reconciliation and entry update one recursion down the tree. Creates and updates
    come in the new list's order, removals after them, in the old list's.
    """
    old_by_id = {entry.id: entry for entry in old}
    new_by_id = {entry.id: entry for entry in new}
    changes: list[ChildChange] = []
    for entry in new:
        previous = old_by_id.get(entry.id)
        if previous is None:
            changes.append(ChildChange(kind="create", id=entry.id, old=None, new=entry))
        elif dispatch := reconcile_entry(previous, entry):
            changes.append(ChildChange(kind="update", id=entry.id, old=previous, new=entry, changes=dispatch))
    for entry in old:
        if entry.id not in new_by_id:
            changes.append(ChildChange(kind="remove", id=entry.id, old=entry, new=None))
    return tuple(changes)


def resolve_names(
    entry: Entry, lookup: Callable[[str], Key[Any, Any] | None], /
) -> tuple[frozendict[Key[Any, Any], bool | str], frozendict[Key[Any, Any], Any]]:
    """**The string→`Key` map, specified rather than assumed.**

    An `Entry` is a record in a configuration file, so its `isolate` and `intercept` fields
    name keys as **strings**, while Algorithm 7 computes `Δ` over actual keys (Line 4). The
    resolution is therefore a named pure function, **total over the entry's named keys**, and
    it **raises `UnknownKey`** on a name no loaded component declares — otherwise a typo in a
    configuration file silently reassigns nothing, which is the worst available failure mode.
    """
    isolate: dict[Key[Any, Any], bool | str] = {}
    for name, value in entry.isolate.items():
        key = lookup(name)
        if key is None:
            raise UnknownKey(name, entry)
        isolate[key] = value
    intercept: dict[Key[Any, Any], Any] = {}
    for name, value in entry.intercept.items():
        key = lookup(name)
        if key is None:
            raise UnknownKey(name, entry)
        intercept[key] = value
    return frozendict(isolate), frozendict(intercept)


def realms_for(
    entry: Entry,
    keys: AbstractSet[Key[Any, Any]],
    local: Callable[[str, Key[Any, Any]], Realm],
    shared: Callable[[str], Realm],
    /,
) -> Realms:
    """The two scoping rules of paper lines 3427-3431, over `resolve_names`' resolved keys.

    It is pure and takes the two factories, so the *lifetime* of a shared realm is not its
    business: that is the `Loader`'s realm table, which implements the rule this function
    cannot — "a realm is discarded once no entry names it".

    `keys` carries only the keys, not `resolve_names`' selectors, so the selector is read back
    out of `entry.isolate` by name and `keys` is what restricts the rules to the resolved set.
    A key `entry.isolate` does not name keeps its default realm, which is also what makes a
    broader `keys` harmless.

    Iteration is in key-name order so the returned table's *insertion* order is stable from
    run to run (`keys` is a set, and `Key`'s hash is a string hash). That is output stability
    for diagnostics only: `Realms` is compared as a mapping and no rule here depends on order.
    """
    resolved: dict[Key[Any, Any], Realm] = {}
    for key in sorted(keys, key=_by_name):
        selector = entry.isolate.get(key.name)
        if selector is True:
            resolved[key] = local(entry.id, key)
        elif isinstance(selector, str):
            resolved[key] = shared(selector)
        # `False`, or no entry at all, selects neither rule: the key keeps its default realm.
    return frozendict(resolved)


def plan_isolation(
    realms: Realms,
    new: Realms,
    tags: frozendict[Key[Any, Any], object],
    store: Store,
    fresh: Callable[[], object],
    /,
) -> IsolationPatch:
    """Algorithm 7 Lines 2-7.

    `d₂` — the provider's own delimiter tag — is dereferenced **through the store slot
    itself**, `store[ρ(k)].fiber.ctx.tag(key)`, with no registry lookup (R-C, the row
    `test_impl_carries_its_provider` stands for): `Impl.fiber.ctx` is reachable by reference
    off the slot the store already gives this function. **`provider_tag` is `NoProvider`
    whenever the store holds no `Impl` at the old realm**, which is the Line 7 case the
    printed line leaves undefined; `plan_splice` and `affected` then both read `d₂ = d₁` as
    **false** — the provider does not satisfy `own` — so Line 12's conjunct fails and no
    binding moves, and Line 17's `(d₂ = d₁)` term is `False`, so an own-agreeing dependent is
    correctly classified as unaffected rather than against a tag that was never read.

    **`d₁`, and the one ordering constraint this function cannot satisfy by itself.** Algorithm
    7's loop is Line 6 (write the entry's fresh tag) *then* Line 7 (read the provider's), and
    that order is the whole mechanism: eq. 64 holds because a tag drawn afresh and written on
    the entry's context is inherited by its descendants and by nothing else, so the provider's
    live read agrees with `d₁` exactly when the provider sits inside the entry's δ_k scope.
    Before the write the entry's own tag is whatever it inherited, which a *sibling* entry
    inherits too, so no comparison made before Line 6 can separate the two. This function is
    pure and cannot perform Line 6, so it takes `d₁` as data: **`tags[key]` when the caller
    supplies one, `fresh()` otherwise.**

    The protocol, which `Loader.patch_isolation` must follow and §2.7 states only as "computes
    every fresh tag … before `ρ'` is written" (that is Line 8, not Line 6):

    1. **first pass** — call this with `tags = frozendict()`. `Δ` is decided and a tag is drawn
       from `fresh()` for every key in it. This pass's `provider_tag`s were read before Line 6
       and carry no usable `own` verdict (see below); the drawn `entry_tag`s are its product.
    2. **Line 6** — write `move.entry_tag` onto `entry.ctx[δ_k]` for every `k` in `patch.delta`
       (`Runtime.rewrite_context`, in place: §2.7(3)).
    3. **second pass** — call this again with `tags = {k: move.entry_tag for …}`. `Δ` and the
       realms come out identical (both are functions of `realms`/`new` alone) and the provider
       reads now see the write, so this is the patch Line 8's swap, `plan_splice` and
       `affected` are driven from. A caller that draws and writes the tag itself, before a
       single call, gets the same patch; the two passes exist because `Δ` is this function's
       own decision and the caller cannot write a tag for a key it has not yet been told about.

    A `RealmMove` whose `entry_tag` came from `fresh()` therefore always reports the provider
    as **not** owning: a tag no context has ever held can equal no live read. That is sound for
    a first pass, and it is also the signature of a caller that skipped step 2 — no binding
    moves and nothing is classified as affected, so a reassignment that silently does nothing
    is the thing to check first.
    """
    named_keys = frozenset(realms) | frozenset(new)
    delta = frozenset(key for key in named_keys if realm_of(realms, key) != realm_of(new, key))
    diff: dict[Key[Any, Any], RealmMove] = {}
    # In name order, so `diff` and the `plan_splice` tuple read off it are ordered the same way
    # twice; `delta` is a `frozenset`. Nothing in Algorithm 7 depends on the order — the moves
    # are per key and independent — so this is output stability, not semantics.
    for key in sorted(delta, key=_by_name):
        old_realm = realm_of(realms, key)
        new_realm = realm_of(new, key)
        entry_tag = tags[key] if key in tags else fresh()
        provider_tag: object = store[old_realm].fiber.ctx.tag(key) if old_realm in store else NoProvider
        diff[key] = RealmMove(old=old_realm, new=new_realm, entry_tag=entry_tag, provider_tag=provider_tag)
    return IsolationPatch(delta=delta, diff=frozendict(diff))


def plan_splice(patch: IsolationPatch, store: Store, /) -> tuple[Splice, ...]:
    """Algorithm 7 Lines 10-14: move the binding **exactly when `d₁ = d₂`** (the provider
    satisfies `own`, eq. 64) and the old slot is occupied while the new one is not.

    `store` is read at Line 10, after the entry's transition, so the occupancy test is against
    the live store rather than against the one `plan_isolation` saw. The returned order is
    `patch.diff`'s, which is key-name order.
    """
    splices: list[Splice] = []
    for key, move in patch.diff.items():
        if move.provider_tag is NoProvider:
            continue  # nothing to read `d₂` off: the provider cannot satisfy `own`
        if move.entry_tag == move.provider_tag and move.old in store and move.new not in store:
            splices.append(Splice(key=key, old=move.old, new=move.new))
    return tuple(splices)


def affected(patch: IsolationPatch, /) -> NotifyTest:
    """Algorithm 7 Lines 15-17, as a `NotifyTest` so it drops straight into `Runtime.notify`.

    `candidate.realms[k] ∈ {s₁, s₂} and (candidate.tags[k] == d₁) != (d₂ == d₁)` — the
    `own`-separation test of paper lines 3473-3477, written here exactly as §1.11 gives it.

    Two things it deliberately does not do. A key outside `Δ` answers `False` rather than
    raising, because Line 16's `diff[k]` is only ever reached for a key `notify` was given.
    And it carries **no `key ∈ candidate.inject` conjunct, by decision rather than omission**
    (settled at wave 2; §1.7 and §1.11 both say so now). Algorithm 7 Line 18 substitutes this
    "in place of **the realm test** of Algorithm 3", and Line 5 is a conjunction — `key ∈
    fiber.inject` *and* the realm test — so the comment names the second conjunct and the
    first one stays where Line 5 puts it, inside `notify`'s own loop. In this port that loop
    is `decisions.candidates`, which applies `key in candidate.inject` itself before calling
    whatever `test` it was handed; `decisions.realm_test` is correspondingly the realm
    comparison alone. That is what makes the two tests interchangeable at one parameter, which
    is the whole of what Line 18 asks for. Growing a membership conjunct here would apply it
    twice on this path and still not be what `realm_test` needs.
    """

    def test(candidate: Candidate, key: Key[Any, Any], /) -> bool:
        move = patch.diff.get(key)
        if move is None:
            return False
        candidate_realm = realm_of(candidate.realms, key)
        if candidate_realm != move.old and candidate_realm != move.new:
            return False
        # `key in` first, so a candidate carrying no delimiter for the key reads as not owning
        # whatever `d₁` is, rather than owning it when `d₁` happens to be `None`.
        candidate_owns = key in candidate.tags and candidate.tags[key] == move.entry_tag
        provider_owns = move.provider_tag is not NoProvider and move.provider_tag == move.entry_tag
        return candidate_owns != provider_owns

    return test


# --- the on-disk tree format ---------------------------------------------------------------
# A shape the design leaves open ("pure serialization", §1.11), so it is written down here and
# checked on the way in. `loader.read_tree` hands this function a file a person may have
# written by hand, and a field it cannot make sense of is refused with a message saying what to
# write rather than dropped: an entry parsed from a typo would configure a fiber nobody asked
# for, which is the same failure `resolve_names`' `UnknownKey` exists to prevent.

_ENTRY_FIELDS = ("id", "url", "isolate", "intercept", "config", "disabled")
_TREE_FIELDS = ("entries", "children")
_CONFIG_FIELDS = ("kind", "value")


def _json_kind(value: object, /) -> str:
    """What a parsed JSON value is, in JSON's own words, for a message that has to say what was
    found where something else was expected."""
    match value:
        case None:
            return "null"
        case bool():
            return f"the boolean {str(value).lower()}"
        case int() | float():
            return f"the number {value!r}"
        case str():
            return f"the string {value!r}"
        case list():
            return "a list"
        case Mapping():
            return "an object"
        case _:
            return type(value).__name__


def _object(data: object, what: str, /) -> Mapping[str, Any]:
    """`data` as a JSON object, or a `ValueError` naming what was found instead."""
    if not isinstance(data, Mapping):
        raise ValueError(f"{what} must be a JSON object, and this one is {_json_kind(data)}")
    return data


def _only(data: object, what: str, allowed: tuple[str, ...], /) -> Mapping[str, Any]:
    """`data` as a JSON object with no field outside `allowed`."""
    table = _object(data, what)
    if unknown := sorted(set(table) - set(allowed)):
        raise ValueError(
            f"{what} has the unknown field(s) {unknown}; write only {list(allowed)}, and check "
            f"the spelling — a field this reader does not know would configure nothing"
        )
    return table


def _config_to_json(config: Any, where: str, /) -> dict[str, Any]:
    """`config` is `Any` (Definition 81), and paper lines 3419-3420 give it one structured
    shape this module must round-trip: "an `@cordisjs/group` entry's config **is its list of
    child entries**." A bare `json.dumps` cannot serialize an `Entry`, so a tuple of entries
    gets its own envelope; everything else passes through as plain JSON, which is what the
    envelope's `kind` tells apart on the way back."""
    if isinstance(config, tuple) and all(isinstance(item, Entry) for item in config):
        return {"kind": "entries", "value": [_entry_to_json(item) for item in config]}
    if isinstance(config, list) and any(isinstance(item, Entry) for item in config):
        raise ValueError(
            f"{where}: 'config' is a list holding an Entry, which this format only round-trips "
            f"as a tuple; model a group's child list as a `tuple[Entry, ...]` (the shape "
            f"`Tree.entries` and `Entry.isolate` already use) and it serializes"
        )
    return {"kind": "json", "value": config}


def _config_from_json(data: object, where: str, /) -> Any:
    """The envelope `_config_to_json` writes, refused rather than silently read as `None`."""
    if data is None:
        return None
    envelope = _only(data, f"{where}: 'config'", _CONFIG_FIELDS)
    match envelope.get("kind"):
        case "entries":
            items = envelope.get("value")
            if not isinstance(items, list):
                raise ValueError(
                    f"{where}: a 'config' of kind \"entries\" carries a JSON list of child "
                    f"entries in 'value', and this one carries {_json_kind(items)}"
                )
            return tuple(_entry_from_json(item) for item in items)
        case "json":
            return envelope.get("value")
        case kind:
            raise ValueError(
                f'{where}: \'config\' must be an envelope — {{"kind": "json", "value": ...}} '
                f'for a plain JSON payload, or {{"kind": "entries", "value": [...]}} for a '
                f"group's list of child entries — and this one's 'kind' is {_json_kind(kind)}. "
                f"`config` is typed `Any`, so the envelope is the only thing that tells a "
                f"nested entry apart from an object that merely looks like one"
            )


def _entry_to_json(entry: Entry, /) -> dict[str, Any]:
    return {
        "id": entry.id,
        "url": entry.url,
        "isolate": dict(entry.isolate),
        "intercept": dict(entry.intercept),
        "config": _config_to_json(entry.config, f"entry {entry.id!r}"),
        "disabled": entry.disabled,
    }


def _entry_from_json(data: object, /) -> Entry:
    fields = _only(data, "an entry", _ENTRY_FIELDS)
    named = fields.get("id")
    where = f"entry {named!r}" if isinstance(named, str) else "an entry"
    for name in ("id", "url"):
        if not isinstance(fields.get(name), str):
            raise ValueError(
                f"{where}: {name!r} must be a string, and this one is "
                f"{_json_kind(fields.get(name))}; every entry records an id and a url "
                f"(Definition 81)"
            )
    disabled = fields.get("disabled", False)
    if not isinstance(disabled, bool):
        raise ValueError(f"{where}: 'disabled' must be true or false, and this one is {_json_kind(disabled)}")
    return Entry(
        id=fields["id"],
        url=fields["url"],
        isolate=_isolate_from_json(fields.get("isolate"), where),
        intercept=_intercept_from_json(fields.get("intercept"), where),
        config=_config_from_json(fields.get("config"), where),
        disabled=disabled,
    )


def _isolate_from_json(data: object, where: str, /) -> frozendict[str, bool | str]:
    """`isolate` selects between two scoping rules per key, so a value that is neither `true`,
    `false` nor a realm name is refused here: `realms_for` would select neither rule for it and
    the entry would come out isolated at nothing."""
    if data is None:
        return frozendict()
    checked: dict[str, bool | str] = {}
    for name, value in _object(data, f"{where}: 'isolate'").items():
        if not isinstance(value, bool | str):
            raise ValueError(
                f"{where}: isolate[{name!r}] is {_json_kind(value)}; write `true` for a local "
                f"realm private to this entry, a string naming a realm shared with every entry "
                f"naming it, or `false` for neither (paper lines 3427-3431)"
            )
        checked[name] = value
    return frozendict(checked)


def _intercept_from_json(data: object, where: str, /) -> frozendict[str, Any]:
    """`intercept` is a key name to that key's metadata (`ℳ_k`), which is `Any`: the monoid
    that merges it belongs to the key, so nothing here can check a value."""
    if data is None:
        return frozendict()
    return frozendict(_object(data, f"{where}: 'intercept'"))


def _tree_to_json(tree: Tree, /) -> dict[str, Any]:
    return {
        "entries": [_entry_to_json(entry) for entry in tree.entries],
        "children": {name: _tree_to_json(child) for name, child in tree.children.items()},
    }


def tree_from_data(data: object, /) -> Tree:
    """A `Tree` from already-parsed data: the one reader, with every field check on it.

    `parse_tree` is this applied to `json.loads(text)`, and the reason it is public is
    `loader.include`, whose payload may carry a parser of its own (`yaml.safe_load`, the
    capability §5.2.1 names and cordis does not vendor). Without this entry point that parser's
    result had to be round-tripped back through `json.dumps` to reach `parse_tree`, which spent
    a serialization and - the reason this is a fix rather than a tidy-up - reported a date or a
    non-`str` key as a `TypeError` from `json`'s encoder instead of as this reader's own message
    naming the entry and saying what to write.
    """
    fields = _only(data, "a tree", _TREE_FIELDS)
    entries = fields.get("entries")
    if entries is not None and not isinstance(entries, list):
        raise ValueError(f"a tree's 'entries' must be a JSON list, and this one is {_json_kind(entries)}")
    raw = fields.get("children")
    children = _object({} if raw is None else raw, "a tree's 'children'")
    return Tree(
        entries=tuple(_entry_from_json(entry) for entry in entries or ()),
        children=frozendict({name: tree_from_data(child) for name, child in children.items()}),
    )


def format_tree(tree: Tree, /) -> str:
    """Pure serialization; the file I/O half is `loader.read_tree`.

    Sorted and indented, because the product of this function is a file a person reads and
    diffs: a configuration the loader writes back (paper lines 3362-3365, "a component that
    revises its own configuration … has the change written back to its entry") should not
    reorder every line of the file it replaces.
    """
    return json.dumps(_tree_to_json(tree), sort_keys=True, indent=2)


def parse_tree(text: str, /) -> Tree:
    """Pure deserialization; the file I/O half is `loader.read_tree`.

    Raises `ValueError` — which is what `json.loads` raises for malformed text as well — on a
    tree, entry or field this format cannot read, naming the entry and saying what to write.
    """
    return tree_from_data(json.loads(text))
