"""The Python authoring surface (DESIGN.md §1.6, paper §6.4).

`@component` builds a `Component` (Definition 48) from a plain function or an async generator
function — an async generator function *is* an `ℑΓ` (paper line 777: "the structure mainstream
languages expose through the `yield` operator … so the model maps directly onto the generators
they already provide").

`Deps`/`Dependency` are §6.4's requirement, which names Python's descriptor protocol
`__get__` by name (paper lines 3819-3820) as the transparent-interposition primitive. The
context's own canonical surface stays `ctx[key]`: `__getattr__` fires only on *misses*, so a
coeffect named `get`, `set`, `use`, `effect`, `isolate`, `intercept`, `registry` or `fiber`
would silently resolve to the method instead — a collision the TS `Proxy` avoids because it
can tell a symbol key from a string one (OD-1). Descriptors are also the only form that gives
per-key static types.

The present package's `venusian`-backed `scan` is **dropped**: Algorithm 10 Line 6 imports a
module by url and reads its exported component, so attach-and-scan has no job left.

`component`'s decorated callable is typed `Callable[[Any, C], Effect]`: §1.6's row spells it
`Callable[[Context, C], Effect]`, and `Any` stands in for `Context` alone — this repository's
dodge for the gate's TYPE_CHECKING-counts-as-an-edge rule (`libs/cordis/CLAUDE.md`, on `Step`).
Keeping `C` in that position is what makes the decorated function's own `config` annotation the
thing mypy solves `C` from, and what rejects a callable of the wrong arity at the decoration.
"""

from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol, overload

from cordis.component import Component, Update
from cordis.effects import Effect
from cordis.keys import Key
from cordis.model import ContextLike

__all__ = ["Dependency", "Deps", "component"]


def _normalize_inject(
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any], /
) -> frozendict[Key[Any, Any], Any]:
    """`d` as a mapping: a plain iterable of keys is Definition 21's degenerate `𝔇_Σ = Set(K)`,
    each key's metadata `d(k)` taken as `None`; a mapping is used as given."""
    if isinstance(inject, Mapping):
        return frozendict(inject)
    return frozendict({key: None for key in inject})


def _declared_name(fn: object, /) -> str:
    """The component's name when `@component` was given none: the function's own `__name__`.

    A callable with no `__name__` — a `functools.partial`, a callable instance — is a legal
    `e` and reaches here as valid input, so the miss is reported as what the author has to do
    rather than as an `AttributeError` from inside the decorator.
    """
    name = getattr(fn, "__name__", None)
    if isinstance(name, str):
        return name
    raise TypeError(
        f"a component's name must be knowable: {fn!r} has no `__name__` "
        "(a functools.partial or a callable instance), so name it at the decoration "
        'with `@component(name="...")`'
    )


class _Decorator(Protocol):
    """`component(...)` without `update`, waiting for its function.

    `C` belongs to the **application**, not to the factory call: with no `update` nothing at
    `component(...)` mentions it, so a factory generic in `C` would have it solved there, to
    `Never`, and every component would take no configuration but `None`.
    """

    def __call__[C](self, fn: Callable[[Any, C], Effect], /) -> Component[C]: ...


@overload
def component(
    *,
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
    update: None = None,
) -> _Decorator: ...


@overload
def component[C](
    *,
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
    update: Update[C],
) -> Callable[[Callable[[Any, C], Effect]], Component[C]]: ...


def component(
    *,
    inject: Iterable[Key[Any, Any]] | Mapping[Key[Any, Any], Any] = (),
    provide: Iterable[Key[Any, Any]] = (),
    name: str | None = None,
    update: Update[Any] | None = None,
) -> Callable[[Callable[[Any, Any], Effect]], Component[Any]]:
    """Build a `Component` (Definition 48) from a function or async generator function.

    The decorated callable is `(ctx: Context, config: C) -> Effect`, with `Any` standing in
    for `Context` (the module docstring says why). `inject` accepts a plain iterable of keys
    (Definition 21's degenerate `𝔇_Σ = Set(K)`) — a `Deps` subclass's own `cls.keys` is one,
    so the descriptor declaration is written once — or a mapping carrying each key's declared
    metadata `d(k)`; `update` is §1.5's optional `config` hook.
    """
    normalized_inject = _normalize_inject(inject)
    normalized_provide = frozenset(provide)

    def decorator(fn: Callable[[Any, Any], Effect]) -> Component[Any]:
        return Component(
            apply=fn,
            inject=normalized_inject,
            provide=normalized_provide,
            name=name if name is not None else _declared_name(fn),
            update=update,
        )

    return decorator


class Deps:
    """A component-local declaration of its dependencies, one `Dependency` per key.

    Subclassed per component, its class attributes being `Dependency` descriptors;
    `__init_subclass__` collects them into `cls.keys`, which is what
    `@component(inject=SomeDeps.keys)` reads, so the declaration is written once.
    """

    __slots__ = ("_ctx",)

    keys: frozenset[Key[Any, Any]] = frozenset()

    def __init__(self, ctx: ContextLike, /) -> None:
        self._ctx: ContextLike = ctx

    def __init_subclass__(cls) -> None:
        """Collect `cls.keys` — every `Dependency` the class and its bases declare.

        **The whole MRO, least-derived first, keyed by attribute name.** `Deps` itself and
        `object` declare no `Dependency`, so neither contributes and neither has to be skipped;
        a mixin that is not a `Deps` subclass does contribute, which stopping at `Deps` would
        drop. Keying by attribute name is what makes a subclass that *overrides* an inherited
        `Dependency` declare one key rather than two: a union of both would put a key in `d`
        the component never reads, and `decisions.target_view` would then withhold the fiber
        until something provided it.
        """
        super().__init_subclass__()
        collected: dict[str, Key[Any, Any]] = {}
        for klass in reversed(cls.__mro__):
            for attribute, value in vars(klass).items():
                if isinstance(value, Dependency):
                    collected[attribute] = value.key
        cls.keys = frozenset(collected.values())


class Dependency[V]:
    """One declared dependency, read through the descriptor protocol.

    **Which chain it walks is fixed and is not a per-call choice:** `__get__` reads the
    `ContextLike` the `Deps` instance was constructed with and delegates to `ctx[self.key]`,
    so the walk starts at *that* context's fiber and runs Algorithm 6 exactly as `ctx[key]`
    does — no frame inspection, no `sys._getframe`, and a `Deps` built on one context never
    resolves against another. An author holding a `Deps` built on a context whose fiber has
    since unloaded gets `InactiveAccess`, the same as `ctx[key]`.
    """

    __slots__ = ("key",)

    def __init__(self, key: Key[V, Any], /) -> None:
        self.key = key

    @overload
    def __get__(self, obj: None, owner: type | None = None, /) -> Dependency[V]: ...

    @overload
    def __get__(self, obj: Deps, owner: type | None = None, /) -> V: ...

    def __get__(self, obj: Deps | None, owner: type | None = None, /) -> V | Dependency[V]:
        """`ctx[self.key]`. `obj is None` (access on the class) returns the descriptor itself.

        The two branches return two different things, so they are declared as two `@overload`s
        rather than as one `-> V` the class-access branch has to be cast into: `SomeDeps.port`
        is statically a `Dependency[int]` for introspection and `deps.port` is statically an
        `int`, which is §1.6's "per-key static types" at both accesses instead of one of them.
        """
        if obj is None:
            return self
        return obj._ctx[self.key]
