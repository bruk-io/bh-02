"""What each row does, said as it happens.

cordis emits no events: the paper's observation of a composition is reading it. A host that
shows reloads and failures as they happen builds its runtime as a `Watched`, which says them
around the three writes a `HostLike` makes (a transition to load, one to unload, a commit to the
store), and publishes `lifecycle` for the rows that listen.

A row's events, in order: `reload` as its setup begins, `bind` for each key it provides, then
`active`. Leaving: `unloading`, `unbind`, `inactive`. A setup that raises: `reload`, `failed`,
`unloading`, `failed-inactive`. An inverse that raises: `teardown-error`. A transition the
runtime cancels: `cancelled`. Work a row reports lost (`lost`): `work-failed`. A listener that
raises: `observe-failed`.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from cordis import Context, FiberLike, FiberState, Impl, Runtime, Store, Target, Uid
from cordis_helpers.registry import Hooks

__all__ = ["LifecycleEvent", "Watched", "lost"]


@dataclass(frozen=True, slots=True)
class LifecycleEvent:
    """One thing a row did. `fiber` is the row's id where the host has one, else the name of its
    component; `key` is the key bound or unbound; `error` the `repr` of what was raised."""

    kind: str
    fiber: str
    uid: int
    key: str | None = None
    error: str | None = None

    def __str__(self) -> str:
        head = f"{self.kind} {self.fiber}#{self.uid}"
        if self.key:
            head = f"{self.kind} {self.key} by {self.fiber}#{self.uid}"
        return f"{head}: {self.error}" if self.error else head


def _unnamed(fiber: FiberLike) -> str | None:
    return None


class Watched(Runtime):
    """A `Runtime` that says what each row does to the listeners added to `lifecycle`.

    A listener runs on the event loop, inside the transition it is told of, so it only takes
    note. `naming` gives a fiber the host's name for it (a row's id), or None."""

    def __init__(self, naming: Callable[[FiberLike], str | None] = _unnamed) -> None:
        super().__init__()
        self.lifecycle: Hooks[Callable[[LifecycleEvent], None]] = Hooks()
        self._naming = naming
        self._names: dict[Uid, str] = {}  # kept: a replaced fiber loses the host's name early
        self._lost: dict[Uid, BaseException] = {}
        self._told: dict[Uid, BaseException] = {}  # the failures already said as `failed`

    def name_by(self, naming: Callable[[FiberLike], str | None]) -> None:
        """Name rows by `naming` from here on: what a host that names them after it has built
        the runtime calls (`Composition` does)."""
        self._naming = naming

    def remove(self, fiber: FiberLike, /) -> None:
        """O-Remove, and what was kept to say of the row goes with it: an error held would keep
        the row alive through its traceback."""
        super().remove(fiber)
        for kept in (self._names, self._lost, self._told):
            kept.pop(fiber.uid, None)

    def work_failed(self, fiber: FiberLike, error: BaseException) -> None:
        """Note that work `fiber` runs beside its setup died (`lost` calls this)."""
        self._lost[fiber.uid] = error
        self._say("work-failed", fiber, error=error)

    def work_error(self, fiber: FiberLike) -> BaseException | None:
        """What this episode of `fiber` reported lost, or None."""
        return self._lost.get(fiber.uid)

    async def reload(self, fiber: FiberLike, target: Target, /) -> None:
        self._lost.pop(fiber.uid, None)
        self._say("reload", fiber)
        try:
            await super().reload(fiber, target)
        except asyncio.CancelledError:
            self._say("cancelled", fiber)
            raise
        if fiber.state is FiberState.ACTIVE:
            if self._to_commit(fiber):
                # A setup's `ctx.set` is committed by a task of its own, queued ahead of this
                # one's next turn: let it, so that `bind` is heard before `active`.
                await asyncio.sleep(0)
            self._say("active", fiber)
        elif _failed_setup(fiber):
            self._say_failed(fiber)
        elif fiber.state is FiberState.INACTIVE:
            self._say("inactive", fiber)

    async def unload(self, fiber: FiberLike, /) -> None:
        if _failed_setup(fiber):
            self._say_failed(fiber)  # a raise from a `ctx.effect`, after the setup had ended
        self._say("unloading", fiber)
        before = fiber.outcome
        try:
            await super().unload(fiber)
        except asyncio.CancelledError:
            self._say("cancelled", fiber)
            raise
        if fiber.outcome is not before and fiber.origin == "recovery":
            self._say("teardown-error", fiber, error=fiber.outcome)  # said as what was raised
        if fiber.state is FiberState.INACTIVE:
            self._say("failed-inactive" if _failed_setup(fiber) else "inactive", fiber)

    def commit(self, store: Store, /) -> None:
        before = {id(held): held for held in self.store.values()}
        super().commit(store)
        after = {id(held): held for held in store.values()}
        for kind, one, other in (("unbind", before, after), ("bind", after, before)):
            for found, held in one.items():
                if found not in other:
                    self._say_binding(kind, held)

    def _to_commit(self, fiber: FiberLike) -> bool:
        """Whether a key `fiber` declares is not yet in the store as its own."""
        realms = fiber.ctx.realms(frozenset(fiber.provide))
        held = (self.store.get(realm) for realm in realms.values())
        return any(impl is None or impl.fiber is not fiber for impl in held)

    def _say_binding(self, kind: str, held: Impl[object]) -> None:
        self._say(kind, held.fiber, key=held.key.name)

    def _say_failed(self, fiber: FiberLike) -> None:
        if fiber.outcome is not None and self._told.get(fiber.uid) is not fiber.outcome:
            self._told[fiber.uid] = fiber.outcome
            self._say("failed", fiber, error=fiber.outcome)

    def _say(
        self, kind: str, fiber: FiberLike, *, key: str | None = None, error: BaseException | None = None
    ) -> None:
        # said from inside a transition: nothing here may raise, or the row's recovery is skipped
        try:
            if (name := self._naming(fiber)) is not None:
                self._names[fiber.uid] = name
        except Exception as raised:
            if kind != "observe-failed":
                self._say("observe-failed", fiber, error=raised)
        event = LifecycleEvent(
            kind,
            self._names.get(fiber.uid, fiber.name),
            fiber.uid,
            key,
            None if error is None else _told_as(error),
        )
        for listener in self.lifecycle:
            try:
                listener(event)
            except Exception as raised:  # a listener must not break the transition it hears of
                if kind != "observe-failed":
                    self._say("observe-failed", fiber, error=raised)


def _told_as(error: BaseException) -> str:
    """The error's `repr`; for a recovery that several inverses raised out of, each of theirs.
    One whose `repr` raises is named by its type, with what that raised."""
    if isinstance(error, BaseExceptionGroup):
        return ", ".join(_told_as(raised) for raised in error.exceptions)
    try:
        return repr(error)
    except Exception as unsayable:
        return f"<{type(error).__name__}: its repr raised {type(unsayable).__name__}: {unsayable}>"


def _failed_setup(fiber: FiberLike) -> bool:
    return fiber.outcome is not None and fiber.origin == "iteration"


def lost(ctx: Context) -> Callable[[BaseException], None]:
    """What a row passes `while_up` as `failed`: the error its work died with is noted on the
    row (`work-failed`, and `active, work failed` in its status) under a `Watched` runtime, and
    handed to the event loop's exception handler under a plain one."""
    return partial(_report, ctx)  # the runtime is looked for when there is an error to give it


def _report(ctx: Context, error: BaseException) -> None:
    host, fiber = ctx.host, ctx.fiber
    if isinstance(host, Watched):
        host.work_failed(fiber, error)
        return
    context = {"message": f"the work of {fiber.name!r} died", "exception": error}
    asyncio.get_running_loop().call_exception_handler(context)
