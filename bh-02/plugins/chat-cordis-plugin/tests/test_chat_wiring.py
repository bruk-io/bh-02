"""The chat row on a runtime: a port swap, a failure reaching the bootstrap."""

import asyncio
from collections.abc import Callable, Mapping
from typing import Any, cast

import pytest

from bh_02_keys import COMMANDS, DONE, INPUT, JOBS, LOOP, OUTPUT
from chat_cordis_plugin.testing import Echo, Noted, Queued, Screen, Typed
from chat_cordis_plugin.wiring import converse
from cordis import Component, Context, Fiber, FiberState, Runtime, component


async def _until(condition: Callable[[], bool]) -> None:
    """Wait for what a test needs to have happened, not for a time to pass (as test_chat.py's
    helper of the same name does: a fixed sleep ends before the work does on a busy machine)."""
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


def model_row(what: object) -> Component[None]:
    @component(provide=(LOOP,), name="loop")
    def loop(ctx: Context, config: None) -> None:
        ctx.set(LOOP, what)

    return loop


def ui_row(input: object, output: object) -> Component[None]:
    @component(provide=(INPUT, OUTPUT), name="ui")
    def ui(ctx: Context, config: None) -> None:
        ctx.set(INPUT, input)
        ctx.set(OUTPUT, output)

    return ui


def commands_row(commands: object, jobs: object) -> Component[None]:
    """The commands and jobs a session also needs, a row of its own as in a real composition."""

    @component(provide=(COMMANDS, JOBS), name="commands")
    def rows(ctx: Context, config: None) -> None:
        ctx.set(COMMANDS, commands)
        ctx.set(JOBS, jobs)

    return rows


def mounted[C](rt: Runtime, row: Component[C]) -> Fiber:
    fiber = rt.root.use(row)
    assert isinstance(fiber, Fiber)
    return fiber


async def removed(rt: Runtime, fiber: Fiber) -> None:
    """Take a row out, so another may provide its keys."""
    fiber.retire()
    await fiber
    rt.remove(fiber)
    await rt.settle()


async def ended(rt: Runtime) -> None:
    """Wait for the chat to end, as the shell does: by `done`."""
    await rt.settle()
    await asyncio.wait_for(cast("asyncio.Task[None]", rt.root.get(DONE)), 2)


async def test_the_session_ends_when_the_input_runs_out() -> None:
    echo, screen = Echo(), Screen()
    rt = Runtime()
    mounted(rt, model_row(echo))
    mounted(rt, ui_row(Typed("hello", None), screen))
    mounted(rt, commands_row(Noted(), Queued()))
    mounted(rt, converse)
    await ended(rt)  # `done` resolves when the loop has ended
    assert screen.shown == ["hello "]
    await rt.shutdown()


@pytest.mark.parametrize(
    ("config", "seen", "ran"),
    [
        (None, [], ["!touch x"]),
        ({}, [], ["!touch x"]),
        ({"verbatim": True}, ["!touch x"], []),
    ],
)
async def test_the_row_s_verbatim_config_sends_every_line_to_the_model(
    config: Mapping[str, Any] | None, seen: list[str], ran: list[str]
) -> None:
    echo, commands = Echo(), Noted()
    rt = Runtime()
    mounted(rt, model_row(echo))
    mounted(rt, ui_row(Typed("!touch x", None), Screen()))
    mounted(rt, commands_row(commands, Queued()))
    rt.root.use(converse, config)
    await ended(rt)
    assert echo.seen == seen and commands.ran == ran
    await rt.shutdown()


async def test_a_verbatim_that_is_not_true_or_false_is_refused() -> None:
    """`verbatim = ""` in a layer would read as false and run `!` lines as commands."""
    rt = Runtime()
    mounted(rt, model_row(Echo()))
    mounted(rt, ui_row(Typed(None), Screen()))
    mounted(rt, commands_row(Noted(), Queued()))
    chat = rt.root.use(converse, {"verbatim": ""})
    assert isinstance(chat, Fiber)
    await rt.settle()
    assert "write `verbatim = true`" in str(chat.outcome) and rt.root.get(DONE) is None
    await rt.shutdown()


async def test_replacing_the_ui_restarts_the_loop_and_keeps_the_conversation() -> None:
    echo = Echo()
    first, second = Screen(), Screen()
    rt = Runtime()
    loop = mounted(rt, model_row(echo))
    ui = mounted(rt, ui_row(Typed("to the first"), first))
    mounted(rt, commands_row(Noted(), Queued()))
    chat = mounted(rt, converse)
    await rt.settle()
    await _until(lambda: first.shown == ["to the first "])

    kept = loop.committed
    await removed(rt, ui)  # the chat row waits: its ports are gone
    assert chat.state is FiberState.INACTIVE
    context = cast("Context", chat.ctx)
    assert [key.name for key in chat.inject if context.get(key) is None] == ["input", "output"]

    mounted(rt, ui_row(Typed("to the second", None), second))
    await ended(rt)
    assert second.shown == ["to the second "]
    assert echo.seen == ["to the first", "to the second"]  # one conversation, two interfaces
    assert loop.state is FiberState.ACTIVE and loop.committed is kept  # the model never restarted
    await rt.shutdown()


async def test_what_a_command_left_for_the_model_survives_the_chat_row_s_restart() -> None:
    """`/model` reloads the loop, and the chat row with it: `!`'s output, held by `commands`
    (a row that does not reload), still goes with the person's next message."""
    commands, typed, screen = Noted(), Typed("!git diff"), Screen()
    first, second = Echo(), Echo()

    rt = Runtime()
    loop = mounted(rt, model_row(first))
    mounted(rt, ui_row(typed, screen))
    mounted(rt, commands_row(commands, Queued()))
    chat = mounted(rt, converse)
    await rt.settle()
    await _until(lambda: commands.ran == ["!git diff"])
    await removed(rt, loop)  # a model switch: the chat row goes down with the loop
    assert chat.state is FiberState.INACTIVE
    mounted(rt, model_row(second))
    typed.type("review this")
    typed.type(None)
    await ended(rt)
    assert first.seen == []
    assert second.seen == ["(the person ran git diff)\n\nreview this"]
    await rt.shutdown()


async def test_an_unexpected_failure_in_the_loop_reaches_the_bootstrap() -> None:
    class Broken:
        async def read(self) -> str | None:
            raise RuntimeError("the terminal fell over")

        async def interrupted(self) -> None:
            await asyncio.Event().wait()

        async def closed(self) -> None:
            await asyncio.Event().wait()

    rt = Runtime()
    mounted(rt, model_row(Echo()))
    mounted(rt, ui_row(Broken(), Screen()))
    mounted(rt, commands_row(Noted(), Queued()))
    mounted(rt, converse)
    with pytest.raises(RuntimeError, match="the terminal fell over"):
        await ended(rt)
    await rt.shutdown()


async def test_a_row_bound_to_the_wrong_shape_fails_the_chat_at_load_with_a_message() -> None:
    rt = Runtime()
    mounted(rt, model_row("not a model"))
    mounted(rt, ui_row(Typed(), Screen()))
    mounted(rt, commands_row(Noted(), Queued()))
    chat = mounted(rt, converse)
    await rt.settle()
    assert chat.outcome is not None
    assert "chat: loop is bound to a str, which is missing reply" in str(chat.outcome)
    await rt.shutdown()


async def test_a_line_typed_during_a_restart_a_command_queued_reaches_the_new_loop() -> None:
    """`/clear` queues the loop's restart in `jobs` and answers; the chat row reads its next line
    only once that is done, so a line typed meanwhile is not read by the row the restart takes
    down (the old loop never sees it, and it is not dropped): the new row reads it, for the new
    loop."""
    pending = Queued()

    class Restarting(Noted):
        async def run(self, line: str) -> str | list[Mapping[str, Any]]:
            pending.hold()  # the command queued a restart
            return await super().run(line)

    typed, screen, first, second = Typed("/clear", "again"), Screen(), Echo(), Echo()
    rt = Runtime()
    loop = mounted(rt, model_row(first))
    mounted(rt, ui_row(typed, screen))
    mounted(rt, commands_row(Restarting(), pending))
    mounted(rt, converse)
    await rt.settle()
    await _until(lambda: {"type": "note", "text": "cleared"} in screen.events)  # /clear answered
    assert first.seen == []  # waiting on the restart, not reading `again`
    await removed(rt, loop)  # the restart: the chat row goes down with the loop, holding no line
    mounted(rt, model_row(second))
    await rt.settle()
    pending.done()
    typed.type(None)
    await ended(rt)
    assert first.seen == [] and second.seen == ["again"]
    await rt.shutdown()
