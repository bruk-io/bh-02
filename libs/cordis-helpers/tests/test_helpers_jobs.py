"""A row's job queue: run one at a time, a failure reported, and the work its own to cancel."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Iterator
from typing import Any

from cordis import Context, Fiber, Inverse, Key, Runtime, component
from cordis_helpers import Job, held, perform, while_up

JOBS: Key[asyncio.Queue[Job]] = Key("jobs")


async def test_a_failed_job_is_reported_and_the_next_one_still_runs() -> None:
    jobs: asyncio.Queue[Job] = asyncio.Queue()
    ran: list[str] = []
    failures: list[str] = []

    async def fails() -> None:
        raise RuntimeError("boom")

    async def works() -> None:
        ran.append("ok")

    await jobs.put(fails)
    await jobs.put(works)
    worker = asyncio.create_task(perform(jobs, failures.append))
    await asyncio.sleep(0.01)
    worker.cancel()
    assert failures == ["RuntimeError: boom"] and ran == ["ok"]


async def test_a_failure_told_asynchronously_is_told_before_the_next_job() -> None:
    """`failed` may return an awaitable (a row telling the person through `output.notice`): it
    is awaited before the next job runs."""
    jobs: asyncio.Queue[Job] = asyncio.Queue()
    said: list[str] = []

    async def fails() -> None:
        raise LookupError("no row 'transcript'")

    async def works() -> None:
        said.append("next job")

    async def tell(failure: str) -> None:
        await asyncio.sleep(0)
        said.append(f"told: {failure}")

    await jobs.put(fails)
    await jobs.put(works)
    worker = asyncio.create_task(perform(jobs, tell))
    await asyncio.sleep(0.01)
    worker.cancel()
    assert said == ["told: LookupError: no row 'transcript'", "next job"]


async def test_a_report_that_raises_is_handed_to_the_loop_and_the_next_job_still_runs() -> None:
    jobs: asyncio.Queue[Job] = asyncio.Queue()
    ran: list[str] = []
    seen: list[str] = []

    async def fails() -> None:
        raise RuntimeError("boom")

    async def works() -> None:
        ran.append("ok")

    async def cannot_tell(failure: str) -> None:
        raise OSError("no terminal")

    loop = asyncio.get_running_loop()
    before = loop.get_exception_handler()
    loop.set_exception_handler(
        lambda _, context: seen.append(f"{context['message']}: {context['exception']}")
    )
    try:
        await jobs.put(fails)
        await jobs.put(works)
        worker = asyncio.create_task(perform(jobs, cannot_tell))
        await asyncio.sleep(0.01)
        worker.cancel()
    finally:
        loop.set_exception_handler(before)
    assert ran == ["ok"]
    assert seen == ["a failed job could not be reported (RuntimeError: boom): no terminal"]


async def test_jobs_run_one_at_a_time_in_order_as_the_row_s_own_work_until_it_leaves() -> None:
    """Put from outside the row (a command another row's task runs), performed by the row's
    `while_up`, which leaves with it: a job put after that never runs."""
    ran: list[str] = []
    gate = asyncio.Event()

    def job(name: str, wait: bool = False) -> Job:
        async def run() -> None:
            ran.append(f"{name} starts")
            if wait:
                await gate.wait()
            ran.append(f"{name} ends")

        return run

    lost: list[BaseException] = []

    @component(provide=(JOBS,))
    def row(ctx: Context, config: None) -> Iterator[Inverse]:
        jobs: asyncio.Queue[Job] = asyncio.Queue()
        yield while_up(perform(jobs, lambda failure: None), lost.append)
        ctx.set(JOBS, jobs)

    rt = Runtime()
    fiber = rt.root.use(row)
    assert isinstance(fiber, Fiber)
    await rt.settle()
    jobs = rt.root.get(JOBS)
    assert jobs is not None
    await jobs.put(job("first", wait=True))
    await jobs.put(job("second"))
    await asyncio.sleep(0.01)
    assert ran == ["first starts"]  # the second waits for the first
    gate.set()
    await asyncio.sleep(0.01)
    assert ran == ["first starts", "first ends", "second starts", "second ends"]
    fiber.retire()
    await fiber
    assert fiber.outcome is None and lost == []
    await jobs.put(job("late"))
    await asyncio.sleep(0.01)
    assert "late starts" not in ran
    await rt.shutdown()


async def test_work_that_ends_with_an_error_is_told_as_it_happens_and_its_stop_raises_nothing() -> None:
    lost: list[BaseException] = []
    error = RuntimeError("bang")

    async def fails() -> None:
        raise error

    stop = while_up(fails(), lost.append)
    await asyncio.sleep(0.01)
    assert lost == [error]  # before anything stops it
    await stop()
    assert lost == [error]


async def test_a_task_the_row_made_itself_is_stopped_like_any_other() -> None:
    """A row that provides its task for another to await passes the task."""
    lost: list[BaseException] = []
    task = asyncio.create_task(asyncio.Event().wait())
    stop = while_up(task, lost.append)
    await stop()
    assert task.cancelled() and lost == []


async def test_the_stop_returns_once_the_work_has_cleaned_up() -> None:
    lost: list[BaseException] = []
    happened: list[str] = []

    async def runs() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.01)
            happened.append("cleaned up")

    stop = while_up(runs(), lost.append)
    await asyncio.sleep(0)
    await stop()
    assert happened == ["cleaned up"] and lost == []
    await stop()  # idempotent


async def test_a_row_holds_a_context_manager_for_as_long_as_it_is_up() -> None:
    said: list[str] = []

    @contextlib.asynccontextmanager
    async def manager() -> AsyncIterator[str]:
        said.append("entered")
        yield "what it gave"
        said.append("left")

    @component()
    async def holding(ctx: Context, config: None) -> AsyncIterator[Inverse]:
        given, leave = await held(manager())
        yield leave
        said.append(given)

    rt = Runtime()
    row: Any = rt.root.use(holding)
    await rt.settle()
    assert said == ["entered", "what it gave"]
    row.retire()
    await row
    assert said == ["entered", "what it gave", "left"]
