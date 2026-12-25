"""The ports and the bridge they share with the app: every way the app ends settles them."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any

import pytest
from textual.message import Message

from tui_cordis_plugin import AppCrashed, Bridge, Frame, TuiInput, TuiOutput
from tui_cordis_plugin.messages import Asked, FrameChanged, Noted, ReplyEnded, ReplyStarted, Shown


class Posted:
    """Stands in for `app.post_message`: keeps what was posted."""

    def __init__(self) -> None:
        self.messages: list[Message] = []

    def __call__(self, message: Message) -> bool:
        self.messages.append(message)
        if isinstance(message, Shown) and message.drawn is not None and not message.drawn.done():
            message.drawn.set_result(None)  # as the app does once it has drawn them
        return True


async def test_a_line_typed_before_anyone_reads_is_kept_for_the_next_read() -> None:
    bridge = Bridge()
    bridge.submit("early")
    assert await TuiInput(bridge).read() == "early"
    waiting = asyncio.ensure_future(TuiInput(bridge).read())
    await asyncio.sleep(0)
    bridge.submit("later")
    assert await waiting == "later"


async def test_leaving_the_app_ends_the_input_and_settles_every_reply() -> None:
    bridge = Bridge()
    reading = asyncio.ensure_future(bridge.line())
    reply_task = asyncio.ensure_future(bridge.interrupted())
    await asyncio.sleep(0)
    bridge.end()
    assert await reading is None
    await asyncio.wait_for(reply_task, 60)
    assert await bridge.line() is None  # and every read after
    await asyncio.wait_for(bridge.interrupted(), 60)  # returns at once: nothing left to stop


async def test_the_input_is_closed_once_the_app_has_ended_and_not_before() -> None:
    """`closed()` is how a command running (a `!` one may take minutes) hears that nobody is
    left to read its answer; Ctrl-C is not it."""
    bridge = Bridge()
    bridge.submit("!sleep 600")
    assert await bridge.line() == "!sleep 600"
    closed = asyncio.ensure_future(TuiInput(bridge).closed())
    assert bridge.interrupt()  # Ctrl-C while the command runs
    await asyncio.sleep(0.01)
    assert not closed.done()
    bridge.end()  # Ctrl-Q
    await asyncio.wait_for(closed, 60)
    await asyncio.wait_for(TuiInput(bridge).closed(), 60)  # and at once from then on


async def test_a_crash_reaches_whoever_reads_next() -> None:
    bridge = Bridge()
    reading = asyncio.ensure_future(bridge.line())
    await asyncio.sleep(0)
    bridge.end(AppCrashed("the app crashed"))
    with pytest.raises(AppCrashed) as raised:
        await reading
    assert raised.value.kind == "ui_crashed" and raised.value.message == "the app crashed"
    with pytest.raises(AppCrashed):
        await bridge.line()


async def test_ctrl_c_stops_a_running_reply_and_says_whether_one_was() -> None:
    bridge = Bridge()
    assert not bridge.interrupt() and not bridge.reply_running
    reply_task = asyncio.ensure_future(TuiInput(bridge).interrupted())
    await asyncio.sleep(0)
    assert bridge.reply_running
    assert bridge.interrupt()
    await asyncio.wait_for(reply_task, 60)
    assert not bridge.reply_running


def test_a_no_in_the_app_is_the_person_s_with_no_other_reason() -> None:
    assert TuiOutput(Posted(), Bridge()).why_no() == ""


async def test_a_question_nobody_can_answer_is_a_no() -> None:
    posted, bridge = Posted(), Bridge()
    output = TuiOutput(posted, bridge)
    asking = asyncio.ensure_future(output.confirm({"name": "python", "input": {"code": "1"}}))
    await asyncio.sleep(0)
    (asked,) = posted.messages
    assert isinstance(asked, Asked) and asked.question["name"] == "python"
    bridge.end()  # the app left with the modal up
    assert await asking is False
    assert await output.confirm({"name": "python", "input": {}}) is False  # nothing posted now
    assert len(posted.messages) == 1


async def test_a_reply_is_posted_event_by_event_and_its_end_closes_the_stream() -> None:
    posted, bridge = Posted(), Bridge()

    async def reply() -> AsyncIterator[Mapping[str, Any]]:
        yield {"type": "text", "text": "a"}
        yield {"type": "text", "text": "b"}

    await TuiOutput(posted, bridge).show(reply())
    assert [type(m) for m in posted.messages] == [ReplyStarted, Shown, Shown, ReplyEnded]
    assert [e["text"] for m in posted.messages if isinstance(m, Shown) for e in m.events] == ["a", "b"]


async def test_events_gather_while_the_app_draws_and_ctrl_c_is_heard_mid_burst() -> None:
    """A reply that yields every event at once (it never waits) is posted in batches, no
    faster than the app draws; and the event loop runs between events, so an interrupt
    arriving mid-burst cancels the reply instead of waiting for all of it."""
    bridge = Bridge()
    shown: list[Shown] = []
    output = TuiOutput(lambda m: shown.append(m) or True if isinstance(m, Shown) else True, bridge)
    read = 0

    async def burst() -> AsyncIterator[Mapping[str, Any]]:
        nonlocal read
        for n in range(100_000):
            read += 1
            yield {"type": "text", "text": f"line {n}\n"}

    reply_task = asyncio.ensure_future(output.show(burst()))
    for _ in range(5):
        await asyncio.sleep(0)
    assert len(shown) == 1  # the first batch is posted, and nothing more until it is drawn
    assert shown[0].drawn is not None and not shown[0].drawn.done()
    shown[0].drawn.set_result(None)  # the app draws it
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert len(shown) == 2 and len(shown[1].events) > 1  # what gathered meanwhile, as one batch
    reply_task.cancel()  # Ctrl-C: the chat session cancels the reply it is racing
    await asyncio.gather(reply_task, return_exceptions=True)
    assert read < 2_000  # the burst was not read to its end first


class _ProviderFailed(Exception):
    def __init__(self) -> None:
        super().__init__("overloaded")
        self.kind, self.message = "overloaded", "overloaded"


@pytest.mark.parametrize("ending", ["raises", "cancelled"])
async def test_every_event_read_is_posted_when_a_reply_stops_while_the_app_is_behind(ending: str) -> None:
    """The app is still drawing the first batch when the reply fails or Ctrl-C cancels the
    reply: what gathered meanwhile (a usage event among it, already in the status bar's total)
    is still posted, so it is drawn and recorded, before the reply's end."""
    bridge = Bridge()
    posted: list[Message] = []
    frame = Frame(lambda m: True)
    output = TuiOutput(lambda m: posted.append(m) or True, bridge, frame.status)  # draws nothing
    gathered = asyncio.Event()

    async def reply() -> AsyncIterator[Mapping[str, Any]]:
        for n in range(4):
            yield {"type": "text", "text": f"t{n} "}
        yield {"type": "usage", "input_tokens": 7, "output_tokens": 3}
        gathered.set()
        if ending == "raises":
            raise _ProviderFailed()
        await asyncio.Event().wait()  # a reply still streaming when Ctrl-C comes

    reply_task = asyncio.ensure_future(output.show(reply()))
    await asyncio.wait_for(gathered.wait(), 60)
    if ending == "cancelled":
        await asyncio.sleep(0)
        reply_task.cancel()
    outcome = (await asyncio.gather(reply_task, return_exceptions=True))[0]
    assert isinstance(outcome, _ProviderFailed if ending == "raises" else asyncio.CancelledError)
    events = [e for m in posted if isinstance(m, Shown) for e in m.events]
    assert [e.get("text") for e in events] == ["t0 ", "t1 ", "t2 ", "t3 ", None]
    assert events[-1]["type"] == "usage" and frame.fields() == {"usage": "7 in · 3 out"}
    assert isinstance(posted[-1], ReplyEnded)


async def test_what_gathered_is_posted_once_the_app_has_drawn_even_if_the_reply_pauses() -> None:
    """An event that came while the app drew the last batch is posted when the app is done
    drawing, not when the next event comes: a reply that pauses (thinking) shows what it said."""
    bridge = Bridge()
    shown: list[Shown] = []
    output = TuiOutput(lambda m: shown.append(m) or True if isinstance(m, Shown) else True, bridge)
    both = asyncio.Event()

    async def reply() -> AsyncIterator[Mapping[str, Any]]:
        yield {"type": "text", "text": "first "}
        yield {"type": "text", "text": "second"}
        both.set()
        await asyncio.Event().wait()  # the model thinks, for as long as it likes

    reply_task = asyncio.ensure_future(output.show(reply()))
    await asyncio.wait_for(both.wait(), 60)
    assert [[e["text"] for e in m.events] for m in shown] == [["first "]]  # "second" gathers
    assert shown[0].drawn is not None
    shown[0].drawn.set_result(None)  # the app draws the first batch
    for _ in range(3):
        await asyncio.sleep(0)
    assert [[e["text"] for e in m.events] for m in shown] == [["first "], ["second"]]
    reply_task.cancel()
    await asyncio.gather(reply_task, return_exceptions=True)


async def test_a_draw_settled_after_the_reply_ended_posts_nothing_more() -> None:
    bridge = Bridge()
    posted: list[Message] = []
    output = TuiOutput(lambda m: posted.append(m) or True, bridge)  # draws when told to

    async def reply() -> AsyncIterator[Mapping[str, Any]]:
        for text in ("a", "b", "c"):
            yield {"type": "text", "text": text}

    await asyncio.wait_for(output.show(reply()), 60)
    assert isinstance(posted[-1], ReplyEnded)
    for message in posted:
        if isinstance(message, Shown) and message.drawn is not None and not message.drawn.done():
            message.drawn.set_result(None)  # the app catches up after the reply's end
    for _ in range(3):
        await asyncio.sleep(0)
    assert isinstance(posted[-1], ReplyEnded)  # nothing drawn twice, nothing after the end
    events = [e["text"] for m in posted if isinstance(m, Shown) for e in m.events]
    assert events == ["a", "b", "c"]


async def test_a_reply_waiting_for_the_app_to_draw_ends_when_the_app_does() -> None:
    bridge = Bridge()
    output = TuiOutput(lambda m: True, bridge)  # an app that never draws

    async def burst() -> AsyncIterator[Mapping[str, Any]]:
        for n in range(10_000):
            yield {"type": "text", "text": f"{n}"}

    reply_task = asyncio.ensure_future(output.show(burst()))
    await asyncio.sleep(0.05)
    assert not reply_task.done()  # waiting for a draw that never comes
    bridge.end()  # Ctrl-Q
    await asyncio.wait_for(reply_task, 60)


async def test_a_reply_stops_being_read_once_the_app_has_ended() -> None:
    posted, bridge = Posted(), Bridge()
    read: list[str] = []

    async def reply() -> AsyncIterator[Mapping[str, Any]]:
        for text in ("a", "b", "c"):
            read.append(text)
            if text == "b":
                bridge.end()
            yield {"type": "text", "text": text}

    await TuiOutput(posted, bridge).show(reply())
    assert read == ["a", "b"]  # the reply was not drained into nowhere


def test_reloads_and_failures_become_notes() -> None:
    class Event:
        def __init__(self, kind: str, fiber: str, error: str | None = None) -> None:
            self.kind, self.fiber, self.error = kind, fiber, error

    posted = Posted()
    output = TuiOutput(posted, Bridge())
    for event in (Event("active", "loop"), Event("active", "loop"), Event("failed", "tools", "boom")):
        output.lifecycle(event)
    notes = [(m.text, m.kind) for m in posted.messages if isinstance(m, Noted)]
    assert notes == [("↻ loop reloaded", "note"), ("✗ tools failed: boom", "failure")]


def test_a_row_up_before_the_app_heard_it_says_reloaded_the_first_time_it_comes_back() -> None:
    """The model row depends on nothing, so it is up before the app observes: its first
    activation the app hears follows its going down (`reload` precedes every setup, the first
    one too, so it is not what marks a reload)."""

    class Event:
        def __init__(self, kind: str, fiber: str) -> None:
            self.kind, self.fiber, self.error = kind, fiber, None

    posted = Posted()
    output = TuiOutput(posted, Bridge())
    for kind, fiber in (
        ("reload", "loop"),
        ("active", "loop"),
        ("unloading", "model"),
        ("reload", "model"),
        ("active", "model"),
    ):
        output.lifecycle(Event(kind, fiber))
    notes = [m.text for m in posted.messages if isinstance(m, Noted)]
    assert notes == ["↻ model reloaded"]  # the loop's first start says nothing


def test_frame_entries_leave_with_their_remover_and_the_latest_push_shows() -> None:
    posted = Posted()
    frame = Frame(posted)
    remove_session = frame.status("session", "abc")
    remove_old = frame.status("jail", "unjailed")
    remove_new = frame.status("jail", "jailed")
    assert frame.fields() == {"session": "abc", "jail": "jailed"}
    remove_new()
    assert frame.fields() == {"session": "abc", "jail": "unjailed"}
    remove_old()
    remove_session()
    remove_session()  # twice is harmless, and posts nothing more
    assert frame.fields() == {}
    assert sum(isinstance(m, FrameChanged) for m in posted.messages) == 6


class _Event:
    """A cordis lifecycle event, as the output's `lifecycle` reads one."""

    def __init__(self, kind: str, fiber: str, error: str | None = None) -> None:
        self.kind, self.fiber, self.error = kind, fiber, error


def test_a_line_kept_between_a_restarted_row_s_old_fiber_and_its_new_one_says_it_waits() -> None:
    """`/clear` restarts `loop`: its old fiber ends `inactive` and the new one's `reload` comes
    later. A line typed in between is kept with no row coming up; the `reload` says it waits."""
    posted = Posted()
    bridge = Bridge()
    output = TuiOutput(posted, bridge)
    for kind in ("bind", "active", "unloading", "inactive"):  # up (binding `loop`), then restarting
        output.lifecycle(_Event(kind, "loop"))
    assert bridge.waiting_on == frozenset()
    assert not bridge.submit("hello")  # kept, and nothing to say it waits for yet
    output.lifecycle(_Event("reload", "loop"))
    output.lifecycle(_Event("reload", "tools"))  # said once, not per row
    notes = [m.text for m in posted.messages if isinstance(m, Noted)]
    assert notes == ["⧗ waiting for loop to start; this message is sent once it is up"]


def test_a_row_never_heard_binding_is_named_once_it_binds() -> None:
    """A row the ui never heard bind a key (it came up before the ui listened) may be a
    status-bar row, which no line waits on: a kept line names it once it binds one."""
    posted = Posted()
    bridge = Bridge()
    output = TuiOutput(posted, bridge)
    for kind in ("unloading", "inactive"):
        output.lifecycle(_Event(kind, "transcript"))
    assert not bridge.submit("hello")
    output.lifecycle(_Event("reload", "transcript"))
    assert not [m for m in posted.messages if isinstance(m, Noted)]  # not known to bind yet
    output.lifecycle(_Event("bind", "transcript"))
    notes = [m.text for m in posted.messages if isinstance(m, Noted)]
    assert notes == ["⧗ waiting for transcript to start; this message is sent once it is up"]


def test_a_sub_agent_s_rows_coming_and_going_say_nothing() -> None:
    """A child's rows (`agents/NAME/...`) are its own conversation's: their lifecycle, a failure
    included, is no note, and no line typed meanwhile waits on them (`--trace` keeps them)."""
    posted = Posted()
    bridge = Bridge()
    output = TuiOutput(posted, bridge)
    for kind in ("bind", "active", "unloading", "inactive", "reload", "active"):
        output.lifecycle(_Event(kind, "agents/general-1/loop"))
    output.lifecycle(_Event("failed", "agents/general-1/model", "boom"))
    output.lifecycle(_Event("reload", "agents/general-1"))
    assert bridge.waiting_on == frozenset()
    assert not [m for m in posted.messages if isinstance(m, Noted)]
    output.lifecycle(_Event("failed", "model", "boom"))  # the session's own row still says so
    assert [m.text for m in posted.messages if isinstance(m, Noted)] == ["✗ model failed: boom"]


async def test_a_line_read_before_any_row_comes_up_says_nothing_later() -> None:
    posted = Posted()
    bridge = Bridge()
    output = TuiOutput(posted, bridge)
    bridge.submit("hello")
    assert await bridge.line() == "hello"
    output.lifecycle(_Event("reload", "loop"))
    assert not [m for m in posted.messages if isinstance(m, Noted)]


async def _answered(*events: Mapping[str, Any]) -> AsyncIterator[Mapping[str, Any]]:
    for event in events:
        yield event


def _notes(posted: Posted) -> list[str]:
    return [m.text for m in posted.messages if isinstance(m, Noted)]


async def test_a_line_typed_while_the_chat_row_waits_on_a_restart_says_so_and_is_read_after() -> None:
    """`/model` answers `restarting` (CONTRACTS.md), and the chat row reads again only once the
    reload it queued in `jobs` is done: a line typed meanwhile is kept, not handed to anyone,
    and says what it waits for. The new chat row's read gets it, and the announcement is
    forgotten with that read."""
    posted = Posted()
    bridge = Bridge()
    output = TuiOutput(posted, bridge)
    reading = asyncio.ensure_future(bridge.line())
    await asyncio.sleep(0)
    assert bridge.submit("/model sonnet") and await reading == "/model sonnet"
    await output.show(
        _answered({"type": "note", "text": "switching"}, {"type": "restarting", "rows": ["model"]})
    )
    assert bridge.waiting_on == {"model"}  # the chat row waits on `jobs`: no reader
    assert not bridge.submit("hello")
    for kind in ("unloading", "inactive", "reload", "active"):
        output.lifecycle(_Event(kind, "model"))  # the restart takes the chat row down and up
    assert await asyncio.wait_for(bridge.line(), 60) == "hello"  # the new chat row reads it
    assert bridge.waiting_on == frozenset()  # forgotten at the read


async def test_a_line_kept_while_the_command_ran_says_it_waits_once_the_restart_is_announced() -> None:
    posted = Posted()
    bridge = Bridge()
    output = TuiOutput(posted, bridge)
    bridge.submit("/clear")
    assert await bridge.line() == "/clear"
    assert not bridge.submit("again")  # typed while /clear runs: it waits for the command
    assert _notes(posted) == []
    await output.show(_answered({"type": "cleared"}, {"type": "restarting", "rows": ["loop", "tools"]}))
    assert _notes(posted) == ["⧗ waiting for loop, tools to start; this message is sent once they are up"]
    assert await bridge.line() == "again"  # the bridge holds nothing back: the chat row's read is when


async def test_a_line_kept_during_a_command_names_no_row_reloading_meanwhile() -> None:
    """`/restart status`: the chat row is busy with the command, not down; a line typed
    meanwhile waits for the command, and a row reloading then is not what it waits on."""
    posted = Posted()
    bridge = Bridge()
    output = TuiOutput(posted, bridge)
    bridge.submit("/restart status")
    assert await bridge.line() == "/restart status"
    assert not bridge.submit("hello")
    for kind in ("unloading", "inactive", "reload"):
        output.lifecycle(_Event(kind, "status"))
    assert bridge.waiting_on == frozenset() and not [n for n in _notes(posted) if n.startswith("⧗")]
    assert await bridge.line() == "hello"


def test_a_status_field_removed_is_gone_at_once_and_the_bar_redrawn() -> None:
    """Nothing keeps a field across a reload: each push leaves with its remover, the earlier push
    of the same field showing again."""
    posted = Posted()
    frame = Frame(posted)
    remove_first = frame.status("jail", "jailed")
    remove_later = frame.status("jail", "unjailed")
    assert frame.fields() == {"jail": "unjailed"}
    posted.messages.clear()
    remove_later()
    assert frame.fields() == {"jail": "jailed"}
    assert [m.what for m in posted.messages if isinstance(m, FrameChanged)] == ["status"]  # redrawn
    remove_first()
    assert frame.fields() == {}


def test_frame_offers_commands_read_afresh() -> None:
    frame = Frame(Posted())
    registered = [{"name": "clear", "help": "start afresh", "usage": ""}]
    withdraw = frame.commands(lambda: registered)
    assert [c["name"] for c in frame.offered_commands()] == ["clear"]
    registered.append({"name": "model", "help": "switch", "usage": "[NAME]"})  # registered later
    assert [c["name"] for c in frame.offered_commands()] == ["clear", "model"]
    withdraw()
    assert frame.offered_commands() == []


async def test_a_ctrl_c_before_the_reply_listens_is_held_for_it() -> None:
    """Between a line being handed out and its reply racing `interrupted()`, Ctrl-C is not lost."""
    bridge = Bridge()
    reading = asyncio.ensure_future(bridge.line())
    await asyncio.sleep(0)
    assert not bridge.interrupt()  # waiting for a line: nothing is running
    bridge.submit("go")
    assert await reading == "go"
    assert bridge.interrupt() and bridge.interrupt_held  # the reply has not started listening
    await asyncio.wait_for(bridge.interrupted(), 60)  # it hears the held Ctrl-C at once
    assert not bridge.interrupt_held


async def test_a_held_ctrl_c_is_dropped_by_the_next_read() -> None:
    """A slash command is not interrupted: its held Ctrl-C must not kill the next reply."""
    bridge = Bridge()
    bridge.submit("/rows")
    assert await bridge.line() == "/rows"
    assert bridge.interrupt()  # busy with the command
    bridge.submit("hello")
    assert await bridge.line() == "hello"
    assert not bridge.interrupt_held
    reply_task = asyncio.ensure_future(bridge.interrupted())
    await asyncio.sleep(0.01)
    assert not reply_task.done()  # the next reply runs until its own Ctrl-C
    assert bridge.interrupt()
    await asyncio.wait_for(reply_task, 60)


async def test_usage_adds_up_into_the_status_bar() -> None:
    posted, bridge = Posted(), Bridge()
    frame = Frame(posted)
    output = TuiOutput(posted, bridge, frame.status)

    async def reply(tokens: int, cost: float | None) -> AsyncIterator[Mapping[str, Any]]:
        yield {"type": "text", "text": "hi"}
        used = {"type": "usage", "input_tokens": tokens, "output_tokens": 10}
        yield used | ({"cost_usd": cost} if cost is not None else {})

    await output.show(reply(1000, None))
    assert frame.fields() == {"usage": "1,000 in · 10 out"}
    await output.show(reply(2000, 0.25))
    assert frame.fields() == {"usage": "3,000 in · 20 out · $0.2500"}


async def test_a_reply_stopped_before_its_output_count_marks_the_totals_as_lower_bounds() -> None:
    posted, bridge = Posted(), Bridge()
    frame = Frame(posted)
    output = TuiOutput(posted, bridge, frame.status)

    async def reply(stopped: bool) -> AsyncIterator[Mapping[str, Any]]:
        yield {"type": "usage", "input_tokens": 1000, "output_tokens": 0, "partial": True}
        yield {"type": "text", "text": "hi"}
        if not stopped:  # the provider's final count
            yield {"type": "usage", "input_tokens": 0, "output_tokens": 10}

    await output.show(reply(stopped=False))
    assert frame.fields() == {"usage": "1,000 in · 10 out"}  # partial only until the count came
    await output.show(reply(stopped=True))
    assert frame.fields() == {"usage": "2,000 in · 10+ out"}
