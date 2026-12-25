"""What a component checks about what it is handed, and says when it is wrong.

cordis links by key alone and passes a configuration through as it was written: what a key
holds, and what a configuration's fields are, are the component's to check. Raise from the
component's body, before it yields anything, and the row fails with the message.
"""

from collections.abc import Mapping

__all__ = ["configured", "require"]


def require[V](value: V, contract: type, what: str) -> V:
    """`value`, if it is a `contract` (a class, or a `runtime_checkable` Protocol); else a
    TypeError saying what it lacks. `what` starts the message: the component and the key, as
    in `require(ctx[LOOP], Loop, "chat: loop")`."""
    try:
        satisfied = isinstance(value, contract)
    except TypeError as e:  # a Protocol that is not runtime_checkable
        raise TypeError(
            f"{what}: {contract.__name__} cannot be a contract: {e}. Decorate the Protocol with "
            f"@runtime_checkable, or use a concrete class."
        ) from e
    if not satisfied:
        raise TypeError(f"{what} is bound to a {type(value).__name__}, which is {_missing(value, contract)}")
    return value


def configured[C](raw: object, want: type[C], owner: str) -> C:
    """The `want` (a dataclass of a component's settings) a configuration says: `raw` is one
    already, or a mapping of its fields, or None for its defaults. A wrong or missing field is a
    TypeError naming `owner`, the component."""
    if isinstance(raw, want):
        return raw
    if raw is None or isinstance(raw, Mapping):
        try:
            return want(**(raw or {}))
        except TypeError as e:
            raise TypeError(f"{owner}: invalid config for {want.__name__}: {e}") from e
    raise TypeError(f"{owner}: config must be a {want.__name__}, got {type(raw).__name__}")


def _missing(value: object, contract: type) -> str:
    """Which members of the contract the value lacks, for the error message."""
    wanted = [n for n in getattr(contract, "__protocol_attrs__", ()) if not n.startswith("_")]
    if not wanted:
        return f"not an instance of {contract.__name__}"
    absent = [n for n in wanted if not hasattr(value, n)]
    return f"missing {', '.join(sorted(absent))}" if absent else "the wrong shape"
