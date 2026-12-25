"""The paper's service broker (section 6.2) with the domain stripped out.

A registry is a value one row binds and many rows contribute to. Each contribution returns
the function that withdraws it, so a contributor yields `registry.register(...)` and cordis keeps
the remover as the undo. Consumers depend on the registry, never on a
contributor: adding or removing one reloads nobody.

Each registration is its own entry, so any subset can be withdrawn in any order. That is what
makes a set of contributors safe to compose from a layer file, where order carries no meaning.
The paper's commutativity condition (Definition 44) also asks that two registrations read the
same in either order:

- `Registry` reads by name, so registrations under different names commute. Under one name they
  do not: the second is refused, whichever row it was, as a second provider of a key is.
- `Hooks` iterates in the order added, there being no order over callables, so that part is its
  readers': a reader that makes anything of what the hooks say sorts it.

**An entry must tolerate its owner's teardown.** The broker counts no requests in flight and drains
none: an entry a consumer took before its remover ran can still be running, or be called, while the
row that registered it unloads (section 6.2's rolling update unloads a provider only once nothing
is in flight). So a callable registered here answers or raises properly after its row's inverses
have run, or its row waits for its own calls in an inverse.
"""

from collections.abc import Callable, Iterator
from operator import itemgetter

__all__ = ["Hooks", "Registry"]


class Registry[T]:
    """Entries by name, read in name order. Two entries cannot share a name; a name is one
    entry."""

    def __init__(self, what: str = "entry") -> None:
        self._what = what  # what an entry is called in messages: "tool", "command"
        self._entries: dict[str, T] = {}

    def register(self, name: str, entry: T) -> Callable[[], None]:
        """Add an entry; returns the remover, which takes only this registration and is
        idempotent."""
        if name in self._entries:
            raise ValueError(
                f"a {self._what} named {name!r} is already registered; a name is one entry, so "
                f"retire the row that registered it first"
            )
        self._entries[name] = entry
        held = True

        def remove() -> None:
            # the name is this registration's until this first runs, and never again, whatever
            # is registered under it afterwards: the same object included
            nonlocal held
            if held:
                held = False
                del self._entries[name]

        return remove

    def get(self, name: str) -> T | None:
        return self._entries.get(name)

    def __contains__(self, name: object) -> bool:
        return name in self._entries

    def __iter__(self) -> Iterator[tuple[str, T]]:
        return iter(sorted(self._entries.items(), key=itemgetter(0)))

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def names(self) -> list[str]:
        return sorted(self._entries)

    @property
    def values(self) -> list[T]:
        return [entry for _, entry in self]


class Hooks[F]:
    """A set of callables whose order must not matter: guards, listeners, policies. Iteration
    follows the order they were added in, which is not part of what a reader may rely on."""

    def __init__(self) -> None:
        self._hooks: list[tuple[object, F]] = []

    def add(self, fn: F) -> Callable[[], None]:
        """Add a hook; returns the remover, which takes only this registration and is
        idempotent. Two rows adding the same function hold two registrations, so either can
        leave without taking the other's."""
        mine = object()
        self._hooks.append((mine, fn))

        def remove() -> None:
            self._hooks[:] = [entry for entry in self._hooks if entry[0] is not mine]

        return remove

    def __iter__(self) -> Iterator[F]:
        # a snapshot, the list copied in one step: a hook may add or remove hooks, and one
        # iterating in a worker thread must not see the list shift under it while the event loop
        # adds or removes one (it would skip a hook, or see one twice)
        return iter([fn for _, fn in list(self._hooks)])

    def __len__(self) -> int:
        return len(self._hooks)
