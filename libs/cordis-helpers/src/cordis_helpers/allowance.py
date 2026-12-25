"""Allowances: seconds of work, which can be paused while a question is open and held while new
work must not start.

An `Allowance` counts the seconds that pass while it is not paused. The allowances a piece of work
is under travel with its asyncio context (`under`), so whoever puts a question pauses all of them
(`paused`) without knowing who set them, and whoever is about to start something new waits for
them to be released (`clear`). A task that must not inherit them is made in
`without_allowances()`.
"""

import asyncio
import contextlib
import contextvars
from collections.abc import Awaitable, Callable, Iterator

__all__ = ["Allowance", "clear", "paused", "under", "without_allowances"]

type _Seconds = Callable[[], float]
type _Sleep = Callable[[float], Awaitable[object]]

# the allowances the running work is under, the outermost first
_UNDER: contextvars.ContextVar[tuple[Allowance, ...]] = contextvars.ContextVar("allowances", default=())


class Allowance:
    """`seconds` of unpaused time, counted from when it is made on `clock` and waited for with
    `sleep`; 0 seconds is an allowance with no end."""

    def __init__(self, seconds: float, clock: _Seconds, sleep: _Sleep) -> None:
        self._size = seconds
        self._clock = clock
        self._sleep = sleep
        self._granted = seconds
        self._used = 0.0  # the unpaused seconds up to `_since`
        self._since = clock()  # when the running count began; unread while paused
        self._pauses = 0
        self._running = asyncio.Event()
        self._running.set()
        self._released = asyncio.Event()
        self._released.set()

    async def spent(self) -> None:
        """Return once the allowance's unpaused seconds have passed; never for an allowance of 0."""
        if not self._size:
            await asyncio.Event().wait()
        while (left := self._granted - self._passed()) > 0:
            if self._pauses:
                await self._running.wait()
            else:
                await self._sleep(left)

    def renew(self) -> None:
        """Give one more allowance of the same size, counted from now."""
        self._granted = self._passed() + self._size

    @property
    def held(self) -> bool:
        """Whether new work under this allowance waits (`clear`)."""
        return not self._released.is_set()

    def hold(self) -> None:
        """Have new work under this allowance wait until `release`. The count goes on."""
        self._released.clear()

    def release(self) -> None:
        """Let new work under this allowance start."""
        self._released.set()

    async def _cleared(self) -> None:
        await self._released.wait()

    def _passed(self) -> float:
        return self._used if self._pauses else self._used + self._clock() - self._since

    def _pause(self) -> None:
        if not self._pauses:
            self._used = self._passed()
            self._running.clear()
        self._pauses += 1

    def _resume(self) -> None:
        self._pauses -= 1
        if not self._pauses:
            self._since = self._clock()
            self._running.set()


@contextlib.contextmanager
def under(allowance: Allowance) -> Iterator[None]:
    """Put the work of this block, and every task it makes, under `allowance` too."""
    token = _UNDER.set((*_UNDER.get(), allowance))
    try:
        yield
    finally:
        _UNDER.reset(token)


@contextlib.contextmanager
def paused() -> Iterator[None]:
    """Stop the count of every allowance of this context for this block: what a question put to a
    person is put inside. Pauses are counted, so each open question must be answered."""
    allowances = _UNDER.get()
    for allowance in allowances:
        allowance._pause()
    try:
        yield
    finally:
        for allowance in allowances:
            allowance._resume()


async def clear() -> None:
    """Return once no allowance of this context is held."""
    while held := [allowance for allowance in _UNDER.get() if allowance.held]:
        await held[0]._cleared()


def without_allowances() -> contextvars.Context:
    """A copy of this context under no allowance, for a task that must neither pause its maker's
    nor be paused or held with them."""
    context = contextvars.copy_context()
    context.run(_UNDER.set, ())
    return context
