"""The terminal bell when a reply finishes while the person is elsewhere (TASK-0089): the line in
hand is done (the chat row reads again) and the terminal has said it lost the focus."""

import asyncio

from textual import events
from textual.pilot import Pilot

from tui_cordis_plugin import BhApp

_SIZE = (100, 30)


class _Belled(BhApp):
    """The app, counting its bells (headless, Textual writes none to count)."""

    rung = 0

    def bell(self) -> None:
        self.rung += 1


async def _hand_out(app: BhApp, pilot: Pilot[None], line: str = "hello") -> asyncio.Task[str | None]:
    """The chat row reads, and a line is typed for it: it is being handled from here."""
    read = asyncio.ensure_future(app.bridge.line())
    await asyncio.sleep(0)
    app.send(line)
    assert await read == line
    await pilot.pause()
    return read


async def _read_again(app: BhApp, pilot: Pilot[None]) -> asyncio.Task[str | None]:
    """The chat row is done with its line and reads the next."""
    read = asyncio.ensure_future(app.bridge.line())
    await pilot.pause()
    return read


async def _end(app: BhApp, *reads: asyncio.Task[str | None]) -> None:
    app.bridge.end(None)
    await asyncio.gather(*reads)


async def test_a_reply_that_finishes_while_unfocused_rings_once() -> None:
    app = _Belled()
    async with app.run_test(size=_SIZE) as pilot:
        await _hand_out(app, pilot)
        app.post_message(events.AppBlur())
        await pilot.pause()
        assert app.rung == 0  # still running
        read = await _read_again(app, pilot)
        assert app.rung == 1
        await _end(app, read)


async def test_a_reply_that_finishes_while_focused_is_silent() -> None:
    app = _Belled()
    async with app.run_test(size=_SIZE) as pilot:
        await _hand_out(app, pilot)
        app.post_message(events.AppBlur())
        app.post_message(events.AppFocus())
        await pilot.pause()
        read = await _read_again(app, pilot)
        assert app.rung == 0
        await _end(app, read)


async def test_lines_queued_behind_a_reply_ring_only_when_the_last_is_done() -> None:
    app = _Belled()
    async with app.run_test(size=_SIZE) as pilot:
        await _hand_out(app, pilot)
        app.send("and then")  # nobody is reading: kept
        app.post_message(events.AppBlur())
        await pilot.pause()
        assert await app.bridge.line() == "and then"
        await pilot.pause()
        assert app.rung == 0
        read = await _read_again(app, pilot)
        assert app.rung == 1
        await _end(app, read)


async def test_leaving_while_unfocused_does_not_ring() -> None:
    app = _Belled()
    async with app.run_test(size=_SIZE) as pilot:
        await _hand_out(app, pilot)
        app.post_message(events.AppBlur())
        await pilot.pause()
        app.bridge.end(None)
        await pilot.pause()
        assert app.rung == 0
