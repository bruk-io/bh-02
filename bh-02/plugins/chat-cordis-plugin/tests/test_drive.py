"""The chat row driven by hand: it owns one piece of work, and provides it as `done`."""

import asyncio

from bh_02_keys import DONE
from chat_cordis_plugin.testing import Echo, Noted, Queued, Screen, Typed
from chat_cordis_plugin.wiring import converse
from cordis.testing import drive


async def test_the_chat_is_exactly_one_piece_of_work_provided_as_done() -> None:
    before = asyncio.all_tasks()
    driven = await drive(
        converse, loop=Echo(), input=Typed(), output=Screen(), commands=Noted(), jobs=Queued()
    )
    assert driven.raised is None
    (work,) = asyncio.all_tasks() - before
    assert len(driven.inverses) == 2  # the work's stop, and `done`'s withdrawal
    assert driven.used == ()
    assert converse.provide == {DONE}
    await driven.revert()
    assert work.cancelled()
