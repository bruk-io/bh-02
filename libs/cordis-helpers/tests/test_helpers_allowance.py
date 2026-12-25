"""Allowances: seconds that run out, can be paused and held, and travel with a task's context."""

import asyncio

from cordis_helpers import Allowance, clear, paused, under, without_allowances


class Time:
    """A clock that moves only when a test says so, and the sleep that waits for it."""

    def __init__(self) -> None:
        self.now = 0.0
        self._moved = asyncio.Event()

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        until = self.now + seconds
        while self.now < until:
            await self._moved.wait()

    async def pass_(self, seconds: float) -> None:
        """Move the clock on and let every task that can now run, run."""
        self.now += seconds
        self._moved.set()
        self._moved = asyncio.Event()
        await settle()


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


def allowance(time: Time, seconds: float) -> Allowance:
    return Allowance(seconds, time.clock, time.sleep)


async def test_an_allowance_is_spent_after_its_seconds_and_not_before() -> None:
    time = Time()
    spent = asyncio.ensure_future(allowance(time, 10).spent())
    await time.pass_(9)
    assert not spent.done()
    await time.pass_(1)
    assert spent.done()


async def test_time_an_allowance_is_paused_is_not_counted() -> None:
    time = Time()
    mine = allowance(time, 10)
    with under(mine):
        spent = asyncio.ensure_future(mine.spent())
        await time.pass_(4)
        with paused():
            await time.pass_(100)
            assert not spent.done()
        await time.pass_(5)
        assert not spent.done()
        await time.pass_(1)
        assert spent.done()


async def test_pauses_nest_so_two_open_questions_need_two_answers() -> None:
    time = Time()
    mine = allowance(time, 10)
    with under(mine):
        spent = asyncio.ensure_future(mine.spent())
        first, second = paused(), paused()
        first.__enter__()
        second.__enter__()
        await time.pass_(50)
        first.__exit__(None, None, None)
        await time.pass_(50)
        assert not spent.done()
        second.__exit__(None, None, None)
        await time.pass_(10)
        assert spent.done()


async def test_an_allowance_of_0_never_ends() -> None:
    time = Time()
    spent = asyncio.ensure_future(allowance(time, 0).spent())
    await time.pass_(1e9)
    assert not spent.done()
    spent.cancel()


async def test_a_renewed_allowance_ends_again_after_one_more_of_its_size() -> None:
    time = Time()
    mine = allowance(time, 10)
    spent = asyncio.ensure_future(mine.spent())
    await time.pass_(10)
    assert spent.done()
    await time.pass_(300)  # however long the question about it took
    mine.renew()
    again = asyncio.ensure_future(mine.spent())
    await time.pass_(9)
    assert not again.done()
    await time.pass_(1)
    assert again.done()


async def test_a_pause_reaches_every_allowance_of_the_context_and_no_other() -> None:
    time = Time()
    outer, inner, other = allowance(time, 10), allowance(time, 10), allowance(time, 10)
    waits = [asyncio.ensure_future(each.spent()) for each in (outer, inner, other)]
    with under(outer), under(inner), paused():
        await time.pass_(10)
    assert [wait.done() for wait in waits] == [False, False, True]
    await time.pass_(10)
    assert all(wait.done() for wait in waits)


async def test_a_task_made_without_allowances_pauses_nothing_of_its_makers() -> None:
    time = Time()
    mine = allowance(time, 10)
    answered = asyncio.Event()

    async def question() -> None:
        with paused():
            await answered.wait()

    with under(mine):
        spent = asyncio.ensure_future(mine.spent())
        task = asyncio.get_running_loop().create_task(question(), context=without_allowances())
        await settle()
        await time.pass_(10)
    assert spent.done()
    answered.set()
    await task


async def test_clear_waits_while_an_allowance_of_the_context_is_held() -> None:
    time = Time()
    mine = allowance(time, 10)
    with under(mine):
        await clear()  # nothing held: at once
        mine.hold()
        assert mine.held
        waiting = asyncio.ensure_future(clear())
        await settle()
        assert not waiting.done()
        mine.release()
        await settle()
        assert waiting.done() and not mine.held


async def test_clear_does_not_wait_for_an_allowance_outside_the_context() -> None:
    held = allowance(Time(), 10)
    held.hold()
    async with asyncio.timeout(1):
        await clear()


async def test_holding_does_not_stop_the_count() -> None:
    time = Time()
    mine = allowance(time, 10)
    mine.hold()
    spent = asyncio.ensure_future(mine.spent())
    await time.pass_(10)
    assert spent.done()


async def test_leaving_under_leaves_the_context_as_it_was() -> None:
    time = Time()
    mine = allowance(time, 10)
    with under(mine):
        pass
    spent = asyncio.ensure_future(mine.spent())
    with paused():
        await time.pass_(10)
    assert spent.done()
