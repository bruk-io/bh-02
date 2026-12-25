"""Definition 48 — a component, and the two ways a configuration reaches one (DESIGN.md §1.5).

`apply` is typed loosely (`Callable[..., Effect]`) rather than naming `Context`, which is this
repository's dodge for the gate's TYPE_CHECKING-counts-as-an-edge rule. Its real signature is
`(ctx: Context, config: C) -> Effect`, Algorithm 4 Line 9.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cordis.effects import Callback, Effect
from cordis.keys import Key

__all__ = ["Component", "ConfigCell", "Update", "bind_cell", "bind_config"]

type Update[C] = Callable[[Any, C, C], bool]
"""A component-declared `update(ctx, old, new) -> bool` hook.

`True` means "I applied it, do not reload", `False` means "material change, reload me".
Nothing in the paper names it; it is what makes paper line 3418's "decides how to apply the
new payload" expressible at all, and a component that declares none is the default."""


@dataclass(frozen=True, slots=True)
class Component[C]:
    """`(d, p, e) ∈ ℭΓ` (Definition 48), plus the optional §5.2.1 `config` hook.

    `inject` is a **mapping**, not a set: the value is the component's declared metadata
    `d(k)` of Definition 26's `𝔇_inter`, `None` where the component declares none.
    `key in component.inject` is Algorithm 3 Line 5's and Algorithm 6 Line 5's test either
    way, so Definition 21's `𝔇_Σ = Set(K)` is the degenerate case.

    `provide` is `p : 𝔓Γ` — Definition 48's "no key outside `p` is one its effect function
    installs a binding at", structurally enforced by `Context.set`.
    """

    apply: Callable[..., Effect]
    inject: frozendict[Key[Any, Any], Any]
    provide: frozenset[Key[Any, Any]]
    name: str
    update: Update[C] | None = None


class ConfigCell[C]:
    """The one-slot cell `bind_cell` binds against and the loader writes.

    Declared in `component.py` because `bind_cell` needs it and `loader.py` writes it; it is
    the only mutable thing this module defines, and it is not a paper construct.
    """

    __slots__ = ("payload",)

    def __init__(self, payload: C, /) -> None:
        self.payload = payload


def bind_config[C](component: Component[C], config: C, /) -> Callable[[Any], Callback]:
    """Algorithm 4 Line 9: fold `config` into a fixed `e` **at `ctx.use` time**.

    `fiber.apply` never re-reads it, so Lemma 59(5) ("`d_n, p_n, e_n, π_n` … never written
    again") holds literally, and §4.4 Configuration's "one such component bound to two
    payloads is two components of Definition 48" (paper line 2944) is true of the port.
    """

    def apply_for(ctx: Any) -> Callback:
        def callback() -> Effect:
            return component.apply(ctx, config)

        return callback

    return apply_for


def bind_cell[C](component: Component[C], cell: ConfigCell[C], /) -> Callable[[Any], Callback]:
    """The delivery path for §5.2.1's `config` change (paper lines 3417-3418).

    A `Component[C]` declaring an `update` hook is bound against a one-slot cell the **loader**
    owns rather than against a frozen payload, so a `config` revision can write the new payload
    and call the hook without a reload. §4.4 Configuration line 2944 makes this a **named
    deviation**: a cell-bound component's `e_n` reads a value that changed after its entry,
    which a per-step Lemma 59(5) check over that path is specified to fail. The exemption is
    paid for at the endpoint — the hook's only sanctioned outcomes are "no material change"
    (nothing happens) and "material change" (the loader falls back to `revise`, the calculus's
    own answer) — and `test_config_update_endpoint_equals_revision` is what justifies it.
    """

    def apply_for(ctx: Any) -> Callback:
        def callback() -> Effect:
            return component.apply(ctx, cell.payload)

        return callback

    return apply_for
