"""The two helpers on their own, and once as rows on a runtime."""

from collections.abc import Callable, Iterator
from itertools import permutations

import pytest

from cordis import Component, Context, Fiber, FiberState, Inverse, Key, Runtime, component
from cordis_helpers import Hooks, Registry, mounted

THINGS: Key[Registry[str]] = Key("things", commutative=True)


def test_each_registration_is_its_own_entry_and_its_remover_takes_only_that() -> None:
    registry: Registry[int] = Registry("number")
    remove_one = registry.register("one", 1)
    remove_two = registry.register("two", 2)
    assert registry.names == ["one", "two"] and registry.values == [1, 2]
    assert list(registry) == [("one", 1), ("two", 2)] and len(registry) == 2
    remove_one()
    assert registry.names == ["two"] and "one" not in registry
    remove_one()  # idempotent
    remove_two()
    assert len(registry) == 0 and registry.get("two") is None


def test_what_a_registry_reads_does_not_say_which_row_registered_first() -> None:
    """Definition 44: two registrations commute only if nothing can tell their orders apart, so
    entries are read by name, never in the order rows came up, or came back."""
    one: Registry[int] = Registry()
    remove_b = one.register("b", 2)
    one.register("a", 1)
    other: Registry[int] = Registry()
    other.register("a", 1)
    other.register("b", 2)
    for registry in (one, other):
        assert registry.names == ["a", "b"] and registry.values == [1, 2]
        assert list(registry) == [("a", 1), ("b", 2)]
    remove_b()  # a row that restarts registers again, last
    one.register("b", 2)
    assert list(one) == list(other)


def test_registrations_revert_in_any_order_and_read_by_what_is_held() -> None:
    """Definition 44 and Theorem 43 over the shipped brokers: in every order of adding and of
    withdrawing, what is read is a function of the entries held, not of how they came or went.
    `Hooks` has no order over callables, so it is read as the set its readers sort."""
    names = ("a", "b", "c")
    for added in permutations(names):
        for removed in permutations(names):
            registry: Registry[str] = Registry()
            hooks: Hooks[str] = Hooks()
            undo = {name: (registry.register(name, name.upper()), hooks.add(name)) for name in added}
            held = set(names)
            for name in removed:
                unregister, unhook = undo[name]
                unregister()
                unhook()
                held.discard(name)
                assert list(registry) == [(left, left.upper()) for left in sorted(held)]
                assert registry.names == sorted(held)
                assert registry.values == [left.upper() for left in sorted(held)]
                assert sorted(hooks) == sorted(held)


def test_two_entries_cannot_share_a_name_and_the_message_says_what_they_are() -> None:
    registry: Registry[int] = Registry("tool")
    registry.register("x", 1)
    with pytest.raises(ValueError, match="a tool named 'x' is already registered"):
        registry.register("x", 2)


def test_a_remover_does_not_take_a_later_entry_under_the_same_name() -> None:
    registry: Registry[int] = Registry()
    remove_first = registry.register("x", 1)
    remove_first()
    registry.register("x", 2)
    remove_first()  # the name is taken by another entry now; leave it
    assert registry.get("x") == 2


async def test_a_spent_remover_does_not_take_the_same_entry_registered_again() -> None:
    """A remover takes its own registration, not the object: a row that withdrew early, and
    leaves later, must not take what another row registered since, even the very same entry."""
    shared = "the one entry"
    removers: list[Callable[[], None]] = []

    @component(provide=(THINGS,))
    def broker(ctx: Context, config: None) -> None:
        ctx.set(THINGS, Registry[str]("thing"))

    @component(inject=(THINGS,))
    def first(ctx: Context, config: None) -> Iterator[Inverse]:
        remove = ctx[THINGS].register("x", shared)
        removers.append(remove)
        yield remove

    @component(inject=(THINGS,))
    def second(ctx: Context, config: None) -> Iterator[Inverse]:
        yield ctx[THINGS].register("x", shared)

    rt = Runtime()
    rt.root.use(broker)
    a = mounted(rt.root, first)
    await rt.settle()
    removers[0]()  # early
    rt.root.use(second)
    await rt.settle()
    a.retire()  # runs the same remover again, as the row's inverse
    await a
    registry = rt.root.get(THINGS)
    assert registry is not None and registry.names == ["x"]
    await rt.shutdown()


def test_hooks_are_a_set_with_per_hook_removal_and_a_snapshot_on_iteration() -> None:
    hooks: Hooks[str] = Hooks()
    remove_a = hooks.add("a")
    hooks.add("b")
    assert list(hooks) == ["a", "b"]
    for h in hooks:
        if h == "a":
            remove_a()  # removing while iterating is safe: iteration is over a snapshot
    assert list(hooks) == ["b"] and len(hooks) == 1


def test_the_same_hook_added_twice_is_two_registrations() -> None:
    """Definition 44: each registration is its own entry, even of one function."""
    hooks: Hooks[str] = Hooks()
    remove_one, remove_two = hooks.add("same"), hooks.add("same")
    remove_one()
    assert list(hooks) == ["same"]
    remove_one()  # idempotent: the other registration stays
    assert list(hooks) == ["same"]
    remove_two()
    assert list(hooks) == []


async def test_contributors_come_and_go_without_reloading_the_broker_or_each_other() -> None:
    @component(provide=(THINGS,))
    def broker(ctx: Context, config: None) -> None:
        ctx.set(THINGS, Registry[str]("thing"))

    def contributor(name: str) -> Component[None]:
        @component(inject=(THINGS,))
        def row(ctx: Context, config: None) -> Iterator[Inverse]:
            yield ctx[THINGS].register(name, name.upper())

        return row

    rt = Runtime()
    b = rt.root.use(broker)
    a = rt.root.use(contributor("a"))
    await rt.settle()  # siblings that start together register in no set order
    c = rt.root.use(contributor("c"))
    await rt.settle()
    assert isinstance(a, Fiber)
    registry = rt.root.get(THINGS)
    assert registry is not None and registry.names == ["a", "c"]
    a.retire()
    await a
    assert registry.names == ["c"] and c.state is FiberState.ACTIVE and b.state is FiberState.ACTIVE
    await rt.shutdown()
