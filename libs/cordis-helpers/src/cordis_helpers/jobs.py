"""Work a row owns: run or held for as long as the row is up, and queued by code in another
row's task.

A row that holds an async context manager for as long as it is up enters it with `held` and
yields the inverse that leaves it.

cordis owns no task a component starts, so a row that keeps one running yields its stop:
`while_up(work, failed)` starts `work` and returns that inverse.

A row's function may be called from another row's task: a slash command runs in the task of the
row that read the line. Work that restarts a row that caller depends on would cancel the task
running it, half-way through. So the row that offers the function keeps a queue and yields
`while_up(perform(jobs, failed), lost)`; the function puts the work there and returns. Jobs run
one at a time, in the order they were put; one that fails is reported to `failed` (which may
tell the person, and is awaited) and the next still runs.
"""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import AbstractAsyncContextManager
from functools import partial
from typing import Any

__all__ = ["Job", "held", "perform", "while_up"]

type Job = Callable[[], Awaitable[None]]


async def held[T](manager: AbstractAsyncContextManager[T]) -> tuple[T, Callable[[], Awaitable[None]]]:
    """Enter `manager` for a row that holds it for as long as it is up: what entering gave, and
    the inverse that leaves it, which the row yields at once. The leave is told of no error.

    There is no inverse until entering has returned, so a manager whose entry raises or is
    cancelled part-way undoes what it had done itself, as Python asks of any `__aenter__`."""
    entered = await manager.__aenter__()

    async def leave() -> None:
        await manager.__aexit__(None, None, None)

    return entered, leave


def while_up(
    work: Coroutine[Any, Any, object] | asyncio.Future[Any], failed: Callable[[BaseException], object]
) -> Callable[[], Awaitable[None]]:
    """Start `work` as a task of its own and return the inverse that stops it: a row yields that,
    and the work runs until the row leaves. A row that provides the task itself (for another to
    await) creates it and passes the task. The inverse cancels it and returns once it has ended.
    An error that ends the work is passed to `failed` as it happens: cordis does not own the
    task, so it reports nothing of it."""
    task = asyncio.ensure_future(work)
    task.add_done_callback(partial(_ended, failed))
    return partial(_stop, task)


def _ended(failed: Callable[[BaseException], object], task: asyncio.Future[Any]) -> None:
    if not task.cancelled() and (error := task.exception()) is not None:
        failed(error)


async def _stop(task: asyncio.Future[Any]) -> None:
    task.cancel()
    await asyncio.wait((task,))  # unlike `await task`, raises nothing of the task's


async def perform(jobs: asyncio.Queue[Job], failed: Callable[[str], Awaitable[None] | None]) -> None:
    """Run the queued jobs one at a time, for as long as the row is up. A job that fails is
    reported (`failed`, one line naming the error; awaited before the next job when it returns
    an awaitable, as a row that tells the person through `output.notice` does) and the next one
    still runs. A report that itself raises goes to the event loop's exception handler, and the
    next job runs all the same: a queue that stopped would leave every later job waiting."""
    while True:
        job = await jobs.get()
        try:
            await job()
        except Exception as error:
            why = f"{type(error).__name__}: {error}"
            try:
                told = failed(why)
                if told is not None:
                    await told
            except Exception as unsaid:
                context = {"message": f"a failed job could not be reported ({why})", "exception": unsaid}
                asyncio.get_running_loop().call_exception_handler(context)
