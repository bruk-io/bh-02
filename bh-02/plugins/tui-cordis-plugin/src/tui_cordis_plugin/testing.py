"""What a test of the app needs: waiting for what it is about to assert.

`pilot.pause()` returns once the process looks idle, which a loaded machine's does before the app
has drawn what it was sent, and a delay long enough on one machine is not on another. So a test
waits for what it is about to assert: `drawn` after it posts to the app, `until` after anything
else."""

import asyncio
import inspect
from collections.abc import Callable
from typing import Any

from textual.pilot import Pilot
from textual.widget import Widget

from tui_cordis_plugin.messages import Shown
from tui_cordis_plugin.widgets import ChatView

__all__ = ["drawn", "until"]


async def until(pilot: Pilot[Any], condition: Callable[[], object], *, within: float = 60.0) -> None:
    """Let the app run until `condition()` is true. `within` only ends a wait for what never
    happens.

    Raises:
        AssertionError: `condition` was still not true after `within` seconds; it is quoted.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within
    while not condition():
        if loop.time() > deadline:
            raise AssertionError(f"waited {within:g} s for: {inspect.getsource(condition).strip()}")
        await pilot.pause(0.02)


async def drawn(pilot: Pilot[Any]) -> None:
    """Let the app run until what was posted to it so far is on screen: the messages handled, the
    chat view's widgets mounted and laid out, and a scroll that waited for that done.

    Raises:
        AssertionError: one of these did not happen (see `until`).
    """
    handled: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    pilot.app.post_message(Shown(drawn=handled))  # nothing to draw: handled after what is queued
    await until(pilot, handled.done)
    chat_view = pilot.app.screen_stack[0].query_one(ChatView)  # under a question's modal too
    await until(
        pilot, lambda: all(each.is_mounted for each in chat_view.walk_children(Widget, with_self=True))
    )
    refreshed = asyncio.Event()
    chat_view.call_after_refresh(refreshed.set)
    await until(pilot, refreshed.is_set)
