"""cordis: composition in space and time, as the paper's API.

A Python 3.15 asyncio port of the Cordis API of "A Programming Paradigm for Spatiotemporal
Composability" (Shi, Zhang, Cui, arXiv:2608.25512). `ctx.effect` is the one primitive every
other operation reduces to (paper §5.1.1); each of Algorithms 1-10 is one pure decision plus
one shell function; `Context` is a real object passed to a component's `apply`.

`DESIGN.md` here is the authoritative design: §0 is the rulings, §1 every public name with its
paper construct, §2 each algorithm's realization, §3 the module layout and the gate.

This namespace is what an author and a bootstrap need. The operator's vocabulary (entries,
trees, reconciliation, the loader handle) is `cordis.composition` and `cordis.loader`; the
unit-test seam is `cordis.testing`. Those three modules and this one are the public surface;
the rest is internal.

This module **defines nothing** — it re-exports (`init-reexport-only`).
"""

from cordis.authoring import Dependency, Deps, component
from cordis.component import Component, ConfigCell, Update, bind_cell, bind_config
from cordis.context import Context
from cordis.effects import (
    Accumulator,
    Callback,
    Chain,
    Composite,
    Dispose,
    Effect,
    Inverse,
    Shape,
    advance,
    compose_effects,
    composite,
    fold,
    lifo,
    read_callback,
    without,
)
from cordis.engine import Guard, Spawn, arm, execute
from cordis.errors import (
    AlreadyProvided,
    CordisError,
    DeadContext,
    EffectAbandoned,
    InactiveAccess,
    ProvisionConflict,
    RecoveryFailed,
    ReentrantDispose,
    StrayCancellation,
    UndeclaredAccess,
    UndeclaredProvision,
    UnknownKey,
)
from cordis.fiber import Fiber
from cordis.inspection import FiberInfo, Inspection
from cordis.keys import Coeffect, Key, KeyEq, Monoid, NoTarget, Operation, Pair, Realm, Uid
from cordis.model import (
    Candidate,
    ContextLike,
    FiberLike,
    FiberState,
    HostLike,
    Impl,
    Instantiation,
    Intercepts,
    NotifyTest,
    Origin,
    Realms,
    Store,
    Target,
    View,
)
from cordis.registry import Runtime

__all__ = [
    "Accumulator",
    "AlreadyProvided",
    "Callback",
    "Candidate",
    "Chain",
    "Coeffect",
    "Component",
    "Composite",
    "ConfigCell",
    "Context",
    "ContextLike",
    "CordisError",
    "DeadContext",
    "Dependency",
    "Deps",
    "Dispose",
    "Effect",
    "EffectAbandoned",
    "Fiber",
    "FiberInfo",
    "FiberLike",
    "FiberState",
    "Guard",
    "HostLike",
    "Impl",
    "InactiveAccess",
    "Inspection",
    "Instantiation",
    "Intercepts",
    "Inverse",
    "Key",
    "KeyEq",
    "Monoid",
    "NoTarget",
    "NotifyTest",
    "Operation",
    "Origin",
    "Pair",
    "ProvisionConflict",
    "Realm",
    "Realms",
    "RecoveryFailed",
    "ReentrantDispose",
    "Runtime",
    "Shape",
    "Spawn",
    "Store",
    "StrayCancellation",
    "Target",
    "Uid",
    "UndeclaredAccess",
    "UndeclaredProvision",
    "UnknownKey",
    "Update",
    "View",
    "advance",
    "arm",
    "bind_cell",
    "bind_config",
    "component",
    "compose_effects",
    "composite",
    "execute",
    "fold",
    "lifo",
    "read_callback",
    "without",
]
