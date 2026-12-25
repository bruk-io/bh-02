"""The read-only view (DESIGN.md §1.15).

`Inspection` is a held view that keeps reading live state — one of the two deliberate class
exceptions this repository names (`Performer` is the other). It builds nothing and mutates
nothing: `fibers` projects the live registry and `bindings` the ACTIVE restriction of the live
store (eq. 46), `quiet` is `decisions.quiet` read over the same projection `settle()` would
agree with by construction, and `explain` renders the registry as one tree for an operator —
each fiber's label and what it is running against, nested by `π`.

Everything but the two read-only methods on `Inspection` is a pure function over values here,
which is what keeps a view that reads live state from being able to disturb it: the three
module functions take a `FiberLike` or a `FiberInfo` and return a projection or a string, and
`explain` is `_nested` (the shape) composed with `_render` (the text) over one snapshot.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from cordis.decisions import Quiescence, digest
from cordis.decisions import quiet as _decide_quiet
from cordis.keys import NoTarget, Realm, Uid
from cordis.model import FiberLike, FiberState, Impl, Origin, Target
from cordis.registry import Runtime

__all__ = ["FiberInfo", "Inspection"]


def _committed_target(fiber: FiberLike, /) -> Target | NoTarget:
    """`ω_n`'s uid projection, or ⊥ where the fiber has never committed one.

    The same reading `calculus._recorded` and `test_cordis_lifecycle.py::is_quiet` give
    `Row.committed`/`Fiber.committed`: `NoTarget` when there is no view to digest, `digest(...)`
    otherwise (R-C's uid-only projection).
    """
    return NoTarget if fiber.committed is None else digest(fiber.committed)


def _render_target(target: Target | NoTarget, /) -> str:
    """One target as an operator reads it: ⊥, `{}` (a real, satisfied empty target — R-D), or
    the declared keys' names, sorted for a stable render."""
    if target is NoTarget:
        return "⊥"
    names = ", ".join(sorted(key.name for key in target))
    return "{" + names + "}"


_NEST = "    "
"""One level of `explain()`'s tree.

Four spaces, deliberately wider than the two the detail line beneath each header is indented
by: a child's header then sits strictly right of its parent's own detail line at every depth,
which is what makes the render a tree rather than two interleaved columns.
"""

_DETAIL = "  "
"""The detail line's own indent beneath its header, narrower than one level of nesting."""


def _parent_uid(fiber: FiberLike, root_uid: Uid, /) -> Uid | None:
    """`π` — Table 2's `fiber.parent.fiber.uid`, with the root marker projected to `None`.

    The marker is not a registry row (`Runtime.rows()` excludes it), so there is no projected
    `FiberInfo` for a root-level fiber's `π` to name and `None` is the honest reading of it —
    the same ⊥ `calculus.Row.parent` spells as its `Root` sentinel.
    """
    parent = fiber.parent.fiber.uid
    return None if parent == root_uid else parent


def _nested(infos: Sequence[FiberInfo], /) -> tuple[tuple[FiberInfo, int], ...]:
    """Every projected fiber paired with its depth, each parent immediately before its children.

    **Total in `infos`**: a fiber whose `parent` names no projected row renders at depth 0
    rather than vanishing. O-Remove's fourth premise forbids dropping a parent while a child of
    it is still registered, so a live `Runtime` reaches no such row today; a view that silently
    lost one would be the worst possible failure for an operator reading a composition that has
    already gone wrong, so the totality is structural here rather than a promise about
    `registry`.
    """
    present = {info.uid for info in infos}
    children = {uid: tuple(info for info in infos if info.parent == uid) for uid in present}

    def below(info: FiberInfo, depth: int, /) -> tuple[tuple[FiberInfo, int], ...]:
        return (
            (info, depth),
            *(pair for child in children[info.uid] for pair in below(child, depth + 1)),
        )

    return tuple(pair for root in infos if root.parent not in present for pair in below(root, 0))


def _render(info: FiberInfo, depth: int, /) -> tuple[str, str]:
    """One fiber's two lines: its header, and what it is running against.

    Exactly two per fiber, so `explain()`'s own line count is a statement about how many rows
    it rendered.
    """
    indent = _NEST * depth
    outcome = "" if info.outcome is None else f": {info.outcome!r}"
    return (
        f"{indent}#{info.uid} ({info.name!r}) {info.label}{outcome}",
        f"{indent}{_DETAIL}running against: {_render_target(info.target)}",
    )


@dataclass(frozen=True, slots=True)
class FiberInfo:
    """One fiber as an operator reads it.

    `parent` is **Table 2's `π`** (`fiber.parent.fiber.uid`, "the fiber owning the context it
    was instantiated on"), carried as a uid and not as nesting, because `FiberInfo` is a flat
    projection of one row; `explain()` is where the uids become the tree an operator reads. It
    is `None` for a fiber instantiated directly on the root: `fiber.parent.fiber` is then the
    root marker, which `Runtime.rows()` excludes, so there is no projected `FiberInfo` for it
    to name.
    """

    uid: Uid
    name: str
    state: FiberState
    origin: Origin
    outcome: BaseException | None
    target: Target | NoTarget
    committed: Target | NoTarget
    retired: bool
    parent: Uid | None

    @property
    def label(self) -> str:
        """**The one place `FAILED` exists** (R-G).

        `"FAILED"` when `fiber.outcome is not None`, otherwise the `FiberState` name — Table
        2's FAILED is this label. It renders the **origin** alongside, because a `"recovery"`
        failure is re-enterable and an `"iteration"` failure is not, and an operator looking at
        a stuck composition needs to know which.

        **The label is therefore sticky, as the design fixes it**: `outcome` is written once
        and never cleared (nothing in `registry` assigns it `None`), so a fiber whose *inverse*
        failed and which a later `notify` has since carried back to ACTIVE still reads `FAILED
        (recovery)` — which is the honest reading of `Fiber.failed`, "`outcome is not None`,
        the FAILED *view*, never a lifecycle state". `FiberInfo.state` is beside it for a
        reader that wants where the fiber stands now rather than what has befallen it.
        """
        if self.outcome is not None:
            return f"FAILED ({self.origin})"
        return self.state.name


class Inspection:
    """A read-only view over a live `Runtime`."""

    __slots__ = ("_runtime",)

    def __init__(self, runtime: Runtime, /) -> None:
        self._runtime = runtime

    def fibers(self) -> Sequence[FiberInfo]:
        """`ctx.registry`, projected.

        Sorted by uid — `Runtime.rows()` promises no order of its own (it is a tuple snapshot
        of a dict that is insertion-ordered only incidentally), and a stable render is what
        `explain()` and a test asserting on it both need.
        """
        root_uid = self._runtime.root.fiber.uid
        return tuple(
            sorted(
                (
                    FiberInfo(
                        uid=fiber.uid,
                        name=fiber.name,
                        state=fiber.state,
                        origin=fiber.origin,
                        outcome=fiber.outcome,
                        target=fiber.target,
                        committed=_committed_target(fiber),
                        retired=fiber.retired,
                        parent=_parent_uid(fiber, root_uid),
                    )
                    for fiber in self._runtime.rows()
                ),
                key=lambda info: info.uid,
            )
        )

    def bindings(self) -> Mapping[Realm, Impl[Any]]:
        """`σ_γ` (eq. 46) — the union over **ACTIVE** fibers alone, not the raw live store.

        A LOADING fiber's own `ctx.set` installs into `Runtime.store` the moment its iteration
        runs, before the fiber itself reaches ACTIVE (Algorithm 5 Lines 13-14 read it the same
        way, through the `active` filter `decisions` applies), and an UNLOADING fiber's
        withdrawal has not necessarily run yet either. `Runtime.store` is therefore eq. 47's
        `σ_γ^K`, the union over **every** fiber, while eq. 46's `σ_γ` — what §1.15 names and
        what resolves a declaration — is the ACTIVE restriction of it, so this filters rather
        than returning the live store as-is. The two coincide at quiescence, which is the gap a
        raw read would hide.

        **Reading `impl.fiber.state` answers the same question `registry`'s own ACTIVE *uid
        set* does**, so the view cannot resolve a key the runtime would not: the two could
        differ only for a binding whose installing fiber is no registry row, and there is no
        such binding — `Context.set` refuses a key outside the setting fiber's `provide`, the
        root marker's `provide` is empty, and O-Remove refuses a row that still provides
        anything.
        """
        return frozendict(
            {
                realm: impl
                for realm, impl in self._runtime.store.items()
                if impl.fiber.state is FiberState.ACTIVE
            }
        )

    def quiet(self) -> bool:
        """`quiet(γ)` (eq. 49), read through `decisions.quiet` so the view and the barrier
        cannot disagree.

        Projects `fibers()` rather than the live rows a second time: `FiberInfo` already
        carries `state`/`target`/`committed`/`outcome` read at the one moment `fibers()` took
        its snapshot, and building `Quiescence` from a second, separate read of the registry
        could disagree with the first if a transition landed in between the two reads.

        **It reads the recorded `fiber.target`; it does not recompute `target_n(γ)`.** That is
        §1.10c's reading — `quiet` reads fiber rows alone, which is what makes it agree with
        `settle()`'s transition count by construction. Algorithm 5 Line 4 records the recomputed
        target in the same await-free block that spawns the transition, so a recorded target is
        always one that *was* recomputed, and wherever a transition is in flight eq. 49's third
        clause answers `False` whatever either reading says. Recomputing here would also mean
        the view resolving declarations — realm tables, the ACTIVE set — rather than reading
        them, which is what `calculus.quiet` is for (the oracle the tests cross-check this
        against, and the one route that does recompute).

        **The two readings are not the same at every settled state, and §11.2 is where they
        part company.** A fiber is refreshed by a notification for a key it *declares*
        (Algorithm 3 Line 5's membership conjunct) while its declaration *resolves* by realm
        (Definition 24), so a composition that puts two keys at one realm can install or
        withdraw a binding that satisfies or breaks a declaration without ever notifying its
        holder. At such a state no transition is in flight, the recorded target is stale — ⊥
        where `target_n(γ)` is not, or non-⊥ where the provision has gone — and this answers
        `True`. §11.2 records that divergence, declines to make notification follow the realm
        (that is a change to Algorithm 3's printed premise and the owner's to take), and says
        the guarantee is to be read narrowly: **the system does not notice that state, and
        `quiet` does not either.** One `Runtime.refresh` on the fiber is what reconciles the two
        readings; `calculus.quiet` recomputes and is therefore the reading that disagrees.
        """
        rows = (
            Quiescence(
                uid=info.uid,
                state=info.state,
                has_outcome=info.outcome is not None,
                target=info.target,
                committed=info.committed,
            )
            for info in self.fibers()
        )
        return _decide_quiet(rows)

    def explain(self) -> str:
        """A rendered tree, nested by `FiberInfo.parent` — a self-instantiating component's
        child renders beneath it, the way Algorithm 4 nested it.

        It renders what a failed fiber *would* be running against, which is what the
        `decide_refresh` ruling and R-H preserve, and which is the operator-visible value of
        recomputing a failed fiber's target: a failed fiber's `FiberInfo.target` is not ⊥
        merely because it failed, and this is where that fact is shown rather than discarded.

        Two pure functions over one `fibers()` snapshot: `_nested` decides the shape (which
        fiber at which depth, parents before children, every projected row once) and `_render`
        writes one fiber's two lines. An empty registry renders `"(no fibers)"` rather than the
        empty string a `join` over nothing would give, because a view that says nothing is
        indistinguishable from one that failed to read.
        """
        infos = self.fibers()
        if not infos:
            return "(no fibers)"
        return "\n".join(line for info, depth in _nested(infos) for line in _render(info, depth))
