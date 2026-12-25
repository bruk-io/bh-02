"""The exception hierarchy (DESIGN.md §1.1).

The bottom of both chains: this module imports nothing from cordis (only `Sequence`, for
`RecoveryFailed.derive`'s signature), which is why its fields are typed `object` rather than
naming `Key`, `Realm` or `FiberState` — `errors = []` is its gate row and naming those would
invert the layering. Every rendering below is therefore duck-typed, and the one renderer,
`_named`, is written against what each of those three actually offers: a `Key`'s `name`, a
`FiberState` member's `name`, an `Entry`'s `id`, and — for a `Realm`, which has neither and
whose equality is identity — its own `repr`, so two realms sharing a label are still told
apart in the message.

Every message names the key, the fiber and the concrete next step, per the repository
convention: an error is part of the product and is written for whoever wrote the component.

Two of these are raised nowhere in the port and are kept as declarations of the paper's own
preconditions: `NotProvided` (Definition 20's `get` precondition, which `Context.get` never
fails, paper line 3330) and `NotTotal` (Definition 76, whose opt-in check is X-4, not built
this phase). Both are named in the gate's `over-exposed-module-symbol` allow list with that
reason.
"""

from collections.abc import Sequence

__all__ = [
    "AlreadyProvided",
    "CordisError",
    "DeadContext",
    "EffectAbandoned",
    "InactiveAccess",
    "NotProvided",
    "NotTotal",
    "ProvisionConflict",
    "RecoveryFailed",
    "ReentrantDispose",
    "StrayCancellation",
    "UndeclaredAccess",
    "UndeclaredProvision",
    "UnknownKey",
]


def _named(thing: object) -> str:
    """How a key, a lifecycle state, an entry or a realm reads in a message.

    A `Key` and a `FiberState` member both answer to `name`, an `Entry` to `id`. A `Realm`
    answers to neither on purpose: it is an identity atom whose `label` is a diagnostic hint
    (OD-14), so rendering the bare label would say "realm db" for each of two distinct realms
    an entry isolated under one name. Falling through to `repr` keeps the identity in the
    message, which is what §1.1's model message (`realm <r#3>`) shows.
    """
    name = getattr(thing, "name", None)
    if isinstance(name, str):
        return name
    identifier = getattr(thing, "id", None)
    if isinstance(identifier, str):
        return identifier
    return str(thing)


def _fiber(fiber: object) -> str:
    """A fiber as `#7 (plugin 'postgres')`, or whatever of that is knowable."""
    uid = getattr(fiber, "uid", None)
    name = getattr(fiber, "name", None)
    if uid is None:
        return _named(fiber)
    if isinstance(name, str):
        return f"#{uid} ({name!r})"
    return f"#{uid}"


class CordisError(Exception):
    """The base of every error cordis raises."""


class AlreadyProvided(CordisError):
    """Definition 20's `set` precondition `k ∉ dom(σ)`, transported along ρ (Definition 25).

    Signalled with no transition (Definition 19): `Context.set` raises it synchronously,
    before any effect is registered.
    """

    def __init__(self, key: object, realm: object, provider: object, /) -> None:
        self.key = key
        self.realm = realm
        self.provider = provider
        super().__init__(
            f"{_named(key)!r} is already provided in realm {_named(realm)} by fiber "
            f"{_fiber(provider)}. Retire that fiber first, or give this one its own realm "
            f"with ctx.isolate({_named(key)!r})."
        )


class NotProvided(CordisError):
    """Definition 20's `get` precondition `k ∈ dom(σ)`.

    Nothing in the port raises it: `Context.get` never fails (paper line 3330) and the
    mediated path raises `InactiveAccess`/`UndeclaredAccess` instead. Kept as a declaration
    of the precondition.
    """

    def __init__(self, key: object, realm: object, /) -> None:
        self.key = key
        self.realm = realm
        super().__init__(
            f"{_named(key)!r} is not provided in realm {_named(realm)}. Declare it in the "
            f"component's `inject` and read it with ctx[{_named(key)!r}], which waits for a "
            f"provider, or use ctx.get, which returns None."
        )


class ProvisionConflict(CordisError):
    """O-Insert's last premise, `∀m. p ∩ p_m = ∅`, read at `(key, realm)` pairs (§4.4)."""

    def __init__(self, key: object, realm: object, holder: object, claimant: object, /) -> None:
        self.key = key
        self.realm = realm
        self.holder = holder
        self.claimant = claimant
        super().__init__(
            f"fiber {_fiber(claimant)} cannot provide {_named(key)!r} in realm "
            f"{_named(realm)}: fiber {_fiber(holder)} already claims it. Provide another key, "
            f"or isolate this one into a realm of its own. A retired fiber keeps its claim until "
            f"it is removed (runtime.remove, once it is inactive)."
        )


class InactiveAccess(CordisError):
    """Algorithm 6 Line 5, `INACTIVE_ACCESS`: a declared key read while nothing is committed."""

    def __init__(self, key: object, fiber: object, /) -> None:
        self.key = key
        self.fiber = fiber
        super().__init__(
            f"fiber {_fiber(fiber)} read {_named(key)!r} while it is not active, so nothing is "
            f"committed to read. Read a declared key only from inside the effect function, "
            f"which runs after every declared key resolves."
        )


class UndeclaredAccess(CordisError):
    """Algorithm 6 Line 6, `UNDECLARED_ACCESS`: a key outside the component's `inject`."""

    def __init__(self, key: object, fiber: object, /) -> None:
        self.key = key
        self.fiber = fiber
        super().__init__(
            f"fiber {_fiber(fiber)} read {_named(key)!r}, which it does not declare. Add it to "
            f"the component's `inject` so the fiber waits for a provider, or read it with "
            f"ctx.get, which enforces nothing and may return None."
        )


class UndeclaredProvision(CordisError):
    """Definition 48's `dom(σ_n) ⊆ p_n`, raised by `Context.set` on a key outside `provide`.

    Without the check, eq. 46's union over the ACTIVE fibers' tables is not a function, and
    O-Insert's disjointness premise, Theorem 70 and Corollary 69 all lose their footing.
    """

    def __init__(self, key: object, fiber: object, /) -> None:
        self.key = key
        self.fiber = fiber
        super().__init__(
            f"fiber {_fiber(fiber)} provided {_named(key)!r}, which it does not declare. Add it "
            f"to the component's `provide`; a fiber's own table may hold only the keys of its "
            f"provision."
        )


class DeadContext(CordisError):
    """`ctx.effect` on a fiber already UNLOADING or INACTIVE, or on a closed episode (OD-7).

    The guard is per *episode*, not per state tag: `fiber.ctx` is built once at instantiation
    and reused, so a push carrying a stale accumulator epoch is refused with this error.
    """

    def __init__(self, fiber: object, state: object, /) -> None:
        self.fiber = fiber
        self.state = state
        super().__init__(
            f"fiber {_fiber(fiber)} registered an effect while {_named(state)}, so nothing "
            f"would revert it. Register every effect from inside the effect function, and let "
            f"a background task stop when its inverse runs."
        )


class ReentrantDispose(CordisError):
    """`dispose()` called from inside its own callback, which would await its own task."""

    def __init__(self, label: str | None, /) -> None:
        self.label = label
        # `label` is optional because `engine.arm`'s is (`label: str | None = None`, §1.9), and
        # §2.1 prints `raise ReentrantDispose(label)` with no coalescing: a non-optional `str`
        # here made that line a strict-mypy error and forced `arm` to invent a placeholder
        # label, which would have renamed the component in the one message that has to name it.
        named = f"the effect {label!r}" if label is not None else "an unlabelled effect"
        super().__init__(
            f"{named} disposed itself from inside its own callback, which would await the task "
            f"it is part of. Return the inverse and let the runtime apply it, or dispose it "
            f"from another task."
        )


class EffectAbandoned(CordisError):
    """Algorithm 1 Line 15 gave up waiting for an armed effect's in-flight step (§2.9).

    Line 15 awaits whatever step the effect was in when Line 14 disarmed it, and the canonical
    plugin shape — "yield the inverse, then loop until cancelled" (§1.10c) — never finishes
    that step at all. An unbounded wait there makes Algorithm 5 Line 26 unable to end, which
    Theorem 73(2) forbids outright, and strands every inverse *behind* the hanging one, which
    §2.9 forbids as well. So the wait is bounded, the step is cancelled, and Line 16's unwind
    runs regardless — and this is how the abandonment is *reported* rather than swallowed, the
    same channel §2.9 gives a raising inverse: it is raised out of `dispose`, `lifo` collects
    it into `RecoveryFailed` and runs the inverses behind it, and `Runtime.unload` records it
    as the fiber's `"recovery"` outcome.

    What is lost is only an **untracked** side effect of that one step: `ctx.set` and
    `ctx.effect` push their inverses synchronously at call time, so everything the step
    installed through cordis is still reverted. `Runtime.shutdown` accepts the same exposure
    for a load it cancels.
    """

    def __init__(self, label: str | None, reason: str, grace: float, /) -> None:
        self.label = label
        self.reason = reason
        self.grace = grace
        named = f"the effect {label!r}" if label is not None else "an unlabelled effect"
        super().__init__(
            f"{named} {reason} within {grace}s of being disarmed, so its step was cancelled "
            f"and the wait abandoned: Algorithm 1 Line 15 cannot block for ever, or the "
            f"fiber's unload never ends and the inverses behind this one never run. Every "
            f"inverse this effect had already yielded was applied. If the effect is a "
            f"background loop, that is the shape to write — `yield` the inverse that stops "
            f"the loop, then await; if the step is legitimately slow, give `arm` a longer "
            f"`grace`."
        )


class StrayCancellation(CordisError):
    """A `CancelledError` came out of a component's own code while nothing cancelled its task.

    It is that code's raise and not the host's cancellation (§4.4, §2.9), so it is reported as
    any other failure is, with the `CancelledError` as its `__cause__`.
    """

    def __init__(self, where: str, /) -> None:
        self.where = where
        super().__init__(
            f"a CancelledError came out of {where} although nothing had cancelled it, so it did "
            f"not finish. It awaited something that had been cancelled: a task it cancelled "
            f"itself, or a future somebody else did. To wait for a task you cancel, use "
            f"`await asyncio.wait((task,))`, which raises nothing of the task's; otherwise "
            f"catch the CancelledError where you expect it."
        )


class UnknownKey(CordisError):
    """An entry's `isolate`/`intercept` names a key no loaded component declares (§1.11)."""

    def __init__(self, name: str, entry: object, /) -> None:
        self.name = name
        self.entry = entry
        super().__init__(
            f"entry {_named(entry)!r} names the key {name!r}, which no loaded component "
            f"declares. Fix the name, or load the component that declares it; a name that "
            f"resolves to nothing would silently reassign nothing."
        )


class NotTotal(CordisError):
    """Definition 76 (total on provision), raised only by X-4's opt-in check.

    X-4 is not built this phase, so nothing raises it; it ships as a declaration of the
    hypothesis Lemma 77 and Theorem 80 rest on.
    """

    def __init__(self, fiber: object, missing: object, /) -> None:
        self.fiber = fiber
        self.missing = missing
        super().__init__(
            f"fiber {_fiber(fiber)} finished loading without providing {_named(missing)!r}, "
            f"which it declares. Provide every declared key with ctx.set before the effect "
            f"function's last step, or drop the key from the component's `provide`."
        )


class RecoveryFailed(BaseExceptionGroup[BaseException]):
    """One or more inverses raised while a fiber's recovery ran (§2.9).

    It derives from `BaseExceptionGroup` and deliberately *not* also from `CordisError`:
    `ExceptionGroup`'s typeshed parameter is bounded to `Exception`, and at runtime an
    `Exception`-derived group refuses a `BaseException` member, which is the restriction
    `lifo`'s group must not have. The cost is that this is not a `CordisError`, so the one
    place it is caught (`Runtime.unload`) catches it by name. `lifo` never puts a
    `CancelledError` in it.
    """

    # typeshed types `derive` as two overloads, the first promising an `ExceptionGroup` for
    # `Exception` members - a promise a `BaseExceptionGroup[BaseException]` subclass cannot keep
    # and does not want to. Without the override, `subgroup`/`split` would hand back a plain
    # `BaseExceptionGroup` and the type the one `except RecoveryFailed` site matches on would be
    # lost. The narrow ignore is the cost of §1.1's deliberate base-class choice.
    def derive(self, excs: Sequence[BaseException], /) -> RecoveryFailed:  # type: ignore[override]
        """Keep the type through `subgroup`/`split`."""
        return RecoveryFailed(self.message, excs)
