"""The chat row driven with fakes and no runtime."""

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any

import pytest

from chat_cordis_plugin import converse
from chat_cordis_plugin.testing import Angry, Echo, Noted, Screen, Typed


async def _until(condition: Callable[[], bool]) -> None:
    """Wait for what a test needs to have happened, not for a time to pass: a fixed sleep ends
    before the work does when the machine is busy (`-n auto`)."""
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def test_converse_replies_until_the_input_runs_out() -> None:
    echo, screen = Echo(), Screen()
    await converse(echo, Typed("hello there", "  ", "again", None), screen)
    assert echo.seen == ["hello there", "again"]  # the blank line was skipped
    assert screen.shown == ["hello there ", "again "]


async def test_converse_shows_a_recoverable_failure_and_carries_on() -> None:
    screen = Screen()
    await converse(Angry(), Typed("one", "two", None), screen)
    assert screen.notices == ["slow down", "slow down"]


async def test_a_failure_without_the_recoverable_shape_is_a_bug_and_propagates() -> None:
    class Broken:
        async def reply(self, message: str, *, typed: str = "") -> AsyncIterator[str]:
            raise RuntimeError("no kind, no message")
            yield  # pragma: no cover

    with pytest.raises(RuntimeError):
        await converse(Broken(), Typed("hi", None), Screen())  # type: ignore[arg-type]


async def test_a_reply_abandoned_mid_stream_is_closed() -> None:
    """The provider's cleanup runs on close; an output that stops reading must trigger it."""
    closed: list[bool] = []

    class Model:
        async def reply(self, message: str, *, typed: str = "") -> AsyncIterator[str]:
            try:
                yield "a"
                yield "b"
            finally:
                closed.append(True)

    class Impatient:
        async def show(self, chunks: AsyncIterator[str]) -> None:
            async for _ in chunks:
                raise RuntimeError("client went away")

        async def notice(self, message: str) -> None: ...

    with pytest.raises(RuntimeError, match="went away"):
        await converse(Model(), Typed("hi", None), Impatient())  # type: ignore[arg-type]
    assert closed == [True]


async def test_an_interrupt_stops_the_reply_says_so_and_the_session_carries_on() -> None:
    class Endless:
        def __init__(self) -> None:
            self.closed = False

        async def reply(self, message: str, *, typed: str = "") -> AsyncIterator[dict[str, Any]]:
            try:
                yield {"type": "text", "text": "thinking about " + message}
                await asyncio.Event().wait()  # a reply that never ends on its own
                yield {"type": "text", "text": "never"}  # pragma: no cover
            finally:
                self.closed = True  # a provider's chance to stop its own work

    model, screen, typed = Endless(), Screen(), Typed("first")
    session = asyncio.create_task(converse(model, typed, screen))
    await _until(lambda: "thinking about first" in screen.shown)  # the reply is running
    typed.interrupt()
    await _until(lambda: {"type": "stop", "reason": "interrupted"} in screen.events)
    assert model.closed  # the reply is closed before the stop is shown
    assert screen.shown[0] == "thinking about first"
    typed.type(None)  # and the session is still reading
    await asyncio.wait_for(session, 1)


async def test_the_stop_notice_carries_the_notes_rows_have_for_it() -> None:
    """After a stopped reply the notes rows have for a stop (`commands.stop_notes`: background
    agents still running) are shown as notes; a reply that ends on its own shows none."""

    class Endless:
        def __init__(self) -> None:
            self.started = False

        async def reply(self, message: str, *, typed: str = "") -> AsyncIterator[dict[str, Any]]:
            self.started = True
            await asyncio.Event().wait()
            yield {}  # pragma: no cover

    notice = "2 background agents still run; /agents stop ends them"
    model, screen, typed, commands = Endless(), Screen(), Typed("first"), Noted()
    commands.stops = [notice]
    session = asyncio.create_task(converse(model, typed, screen, commands))
    await _until(lambda: model.started)  # the reply is running
    typed.interrupt()
    await _until(lambda: {"type": "note", "text": notice} in screen.events)  # the notes are shown
    assert screen.events[-2:] == [
        {"type": "stop", "reason": "interrupted"},
        {"type": "note", "text": notice},
    ]
    typed.type(None)
    await asyncio.wait_for(session, 1)
    done = Screen()
    await converse(Echo(), Typed("hi", None), done, commands)
    assert all(e.get("type") != "note" for e in done.events)


async def test_a_line_the_commands_claim_goes_to_them_and_never_to_the_model() -> None:
    """Which lines are commands is the `commands` value's to say (`claims`), not the chat's."""
    echo, screen, commands = Echo(), Screen(), Noted("/rows", "!ls", "/model haiku")
    lines = ("/rows", "/tmp/app.py is broken", "!ls", "/model haiku", None)
    await converse(echo, Typed(*lines), screen, commands)
    assert commands.ran == ["/rows", "!ls", "/model haiku"]
    assert echo.seen == ["/tmp/app.py is broken"]  # not claimed: the model's
    assert {"type": "note", "text": "ran /model haiku"} in screen.events


async def test_verbatim_every_line_is_the_model_s_and_none_is_a_command() -> None:
    """A task piped in (a headless run) may start `!` or `/`: it goes to the model as written and
    is never asked about, let alone run. What a command already holds is told as before."""

    class Watched(Noted):
        def __init__(self) -> None:
            super().__init__()
            self.asked: list[str] = []

        def claims(self, line: str) -> bool:
            self.asked.append(line)
            return super().claims(line)

    echo, commands = Echo(), Watched()
    commands.held = ["(the person ran ls)"]
    await converse(echo, Typed("!touch x", "/clear", None), Screen(), commands, verbatim=True)
    assert echo.seen == ["(the person ran ls)\n\n!touch x", "/clear"]
    assert commands.asked == [] and commands.ran == []


async def test_what_the_commands_hold_for_the_model_goes_with_the_next_message() -> None:
    """`!`'s output, which `commands` holds (`take_for_model`), waits for the person's next
    message, in front of it: commands in between keep it, and the message after that has
    nothing in front of it."""
    echo, screen = Echo(), Screen()
    lines = ("!git status", "/rows", "!ls", "what changed?", "and now?", None)
    await converse(echo, Typed(*lines), screen, Noted())
    assert echo.seen == [
        "(the person ran git status)\n\n(the person ran ls)\n\nwhat changed?",
        "and now?",
    ]
    assert {"type": "note", "text": "git status printed this"} in screen.events  # shown
    assert "(the person ran ls)" not in str(screen.events)  # the model's, not the person's


async def test_a_command_running_when_the_person_leaves_is_cancelled_and_the_chat_ends() -> None:
    """A `!` command may run for minutes: once the input closes (Ctrl-Q, `/exit`), nobody is
    left to read its answer, so it is cancelled (its own cleanup ends what it started) and the
    chat ends at once, rather than bh-02 living on, blank, until the command ends."""

    class Hanging(Noted):
        def __init__(self) -> None:
            super().__init__()
            self.started, self.cleaned_up = asyncio.Event(), False

        async def run(self, line: str) -> str | list[Mapping[str, Any]]:
            self.started.set()
            try:
                await asyncio.Event().wait()  # a command that never ends on its own
            finally:
                self.cleaned_up = True
            return "never"  # pragma: no cover

    commands, screen, typed = Hanging(), Screen(), Typed("!sleep 600")
    session = asyncio.create_task(converse(Echo(), typed, screen, commands))
    await asyncio.wait_for(commands.started.wait(), 1)
    typed.interrupt()  # Ctrl-C stops a reply, not a command: it runs on
    # No event to wait for: a running command races only `input.closed()` (`_unless_closed`),
    # never `input.interrupted()`, so nothing ever wakes to read the interrupt. One loop turn
    # stands in for the event there isn't one for.
    await asyncio.sleep(0)
    assert not session.done() and not commands.cleaned_up
    typed.close()
    await asyncio.wait_for(session, 1)
    assert commands.cleaned_up and screen.events == []


async def test_a_command_that_answers_runs_to_its_end_and_its_answer_is_shown() -> None:
    """A Ctrl-C while a command runs is not the input closing: the command answers, and the
    chat carries on."""

    class Slow(Noted):
        def __init__(self) -> None:
            super().__init__()
            self.go, self.started = asyncio.Event(), asyncio.Event()

        async def run(self, line: str) -> str | list[Mapping[str, Any]]:
            self.started.set()
            await self.go.wait()
            return await super().run(line)

    commands, screen, typed, echo = Slow(), Screen(), Typed("!make"), Echo()
    session = asyncio.create_task(converse(echo, typed, screen, commands))
    await asyncio.wait_for(commands.started.wait(), 1)  # the command is running
    typed.interrupt()
    # No event to wait for: as above, a running command races only `input.closed()`, never
    # `input.interrupted()`, so nothing ever wakes to read the interrupt. One loop turn stands
    # in for the event there isn't one for.
    await asyncio.sleep(0)
    commands.go.set()
    typed.type("well?")
    typed.type(None)
    await asyncio.wait_for(session, 1)
    assert {"type": "note", "text": "make printed this"} in screen.events
    assert echo.seen == ["(the person ran make)\n\nwell?"]


async def test_what_a_command_holds_never_reaches_a_reply_already_running() -> None:
    """A `!` line typed during a reply is read, and run, once the reply has ended, so its output
    goes with the message after it, never into the reply."""

    class Gated:
        def __init__(self) -> None:
            self.seen: list[str] = []
            self.go = asyncio.Event()

        async def reply(self, message: str, *, typed: str = "") -> AsyncIterator[dict[str, Any]]:
            self.seen.append(message)
            await self.go.wait()
            yield {"type": "text", "text": "done"}

    model, screen, commands, typed = Gated(), Screen(), Noted(), Typed("first")
    session = asyncio.create_task(converse(model, typed, screen, commands))
    await _until(lambda: model.seen == ["first"])  # the reply is running
    typed.type("!pytest")
    # An absence has no event to wait for. The chat reads no line while a reply runs, so one turn
    # of the loop (no clock to race) is enough for a read during the reply to run `!pytest`.
    await asyncio.sleep(0)
    assert commands.ran == [] and model.seen == ["first"]  # the reply is running: nothing else is
    model.go.set()
    await _until(lambda: commands.ran == ["!pytest"])
    typed.type("why did it fail?")
    typed.type(None)
    await asyncio.wait_for(session, 1)
    assert model.seen == ["first", "(the person ran pytest)\n\nwhy did it fail?"]


async def test_a_command_that_answers_with_events_has_them_shown_as_they_are() -> None:
    """`/clear` answers `cleared` then a note: the ui is shown both, in order, and no model."""
    echo, screen = Echo(), Screen()
    await converse(echo, Typed("/clear", None), screen, Noted())
    assert screen.events == [{"type": "cleared"}, {"type": "note", "text": "cleared"}]
    assert echo.seen == []


async def test_the_loop_is_told_what_the_person_typed_apart_from_what_commands_held() -> None:
    """The message carries the `!` output held for the model; `typed` is the person's line alone,
    and a command reaches no loop."""
    echo, commands = Echo(), Noted()
    await converse(echo, Typed("!make", "/rows", "why did it fail?", "thanks", None), Screen(), commands)
    assert echo.seen == ["(the person ran make)\n\nwhy did it fail?", "thanks"]
    assert echo.typed == ["why did it fail?", "thanks"]
