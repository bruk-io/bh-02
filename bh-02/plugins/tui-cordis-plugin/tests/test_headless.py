"""The headless rows: what answers in place of the app when nobody is at the keyboard. The task
once, the answer alone on standard output, everything else on standard error, every question
answered by the run's own allowance, and no end while a sub-agent runs."""

import asyncio
import io
import json
from collections.abc import AsyncIterator, Callable, Mapping
from pathlib import Path
from typing import Any, cast

import pytest

from bh_02_keys import FRAME, INPUT, LIFECYCLE, LOADER, OUTPUT, ROSTER
from cordis import Context, Fiber, Runtime, component
from tui_cordis_plugin import (
    HeadlessConfig,
    HeadlessFrame,
    HeadlessInput,
    HeadlessOutput,
    History,
    headless,
    headless_agents,
)

type Json = Mapping[str, Any]

_PYTHON = {"name": "python", "title": "Run this python code?", "lines": ["x = 1"]}
_OF_A_SUB_AGENT = {**_PYTHON, "agent": {"name": "explore-1", "type": "explore"}}


def _text(said: str) -> Json:
    return {"type": "text", "text": said}


def _call(name: str) -> Json:
    return {"type": "tool_call", "id": "c1", "name": name, "input": {"code": "x = 1"}}


_RESULT: Json = {"type": "tool_result", "call_id": "c1", "content": "ok", "is_error": False}
_ANSWERED: Json = {"type": "stop", "reason": "answered"}


async def _events(*events: Json) -> AsyncIterator[Json]:
    for event in events:
        yield event


class _Run:
    """The headless values over streams of the test's own, a loader that is settled and a frame
    with no roster unless one is handed to it."""

    def __init__(
        self, *, allow: bool = False, history: History | None = None, task: str = "the task"
    ) -> None:
        self.out, self.err = io.StringIO(), io.StringIO()
        self.frame = HeadlessFrame()
        self.output = HeadlessOutput(lambda: allow, self.out, self.err, history)
        self.settled = asyncio.Event()
        self.settled.set()
        self.input = HeadlessInput(task, self.output, self.settled.wait, self.frame.idle)

    def refused(self) -> list[str]:
        return [line for line in self.err.getvalue().splitlines() if line.startswith("- ")]


class _Roster:
    """The `roster` value: the test says how many run, and every watcher hears of it."""

    def __init__(self, count: int = 0) -> None:
        self.count = count
        self.heard: list[Callable[[], None]] = []

    def running(self) -> int:
        return self.count

    def watch(self, hear: Callable[[], None]) -> Callable[[], None]:
        self.heard.append(hear)
        return lambda: self.heard.remove(hear)

    def say(self, count: int) -> None:
        self.count = count
        for hear in tuple(self.heard):
            hear()


@pytest.mark.parametrize("allow", [True, "yes", 1, None])
def test_an_allowance_that_is_not_callable_is_refused(allow: object) -> None:
    """No TOML value is callable, so no layer or `--patch` file can turn the allowance on."""
    with pytest.raises(TypeError, match="only `bh-02 run --allow-all` allows"):
        HeadlessConfig(task="t", allow=cast(Any, allow))


def test_a_task_that_is_not_text_is_refused() -> None:
    with pytest.raises(TypeError, match="`task`"):
        HeadlessConfig(task=cast(Any, 3), allow=lambda: False)


@pytest.mark.parametrize("allow", [False, True])
async def test_confirm_answers_what_the_run_allows_and_keeps_what_it_refused(allow: bool) -> None:
    run = _Run(allow=allow)
    assert await run.output.confirm(_PYTHON) is allow
    assert await run.output.confirm(_OF_A_SUB_AGENT) is allow
    assert run.output.why_no() == "this run has nobody to ask"
    run.output.report()
    assert run.refused() == (
        []
        if allow
        else [
            "- Run this python code (1 line)?",
            "- Run this python code (1 line)? (asked by agent explore-1 (explore))",
        ]
    )
    assert run.out.getvalue() == ""


async def test_the_refusal_list_is_written_once_after_an_answer() -> None:
    run = _Run()
    assert await run.input.read() == "the task"
    await run.output.confirm(_PYTHON)
    await run.output.show(_events(_text("done"), _ANSWERED))
    assert await run.input.read() is None
    run.output.report()  # the row leaving: nothing is left to say
    assert run.refused() == ["- Run this python code (1 line)?"]
    assert run.err.getvalue().count("refused") == 1


async def test_the_refusal_list_is_written_once_after_a_model_failure() -> None:
    run = _Run()
    await run.input.read()
    await run.output.confirm(_PYTHON)
    await run.output.notice("the model is overloaded")  # the chat row, on a failed reply
    with pytest.raises(Exception, match="no answer"):
        await run.input.read()
    run.output.report()
    assert run.refused() == ["- Run this python code (1 line)?"]
    assert "error: the model is overloaded" in run.err.getvalue()
    assert run.out.getvalue() == ""


async def test_a_run_with_nothing_refused_prints_no_list() -> None:
    run = _Run()
    await run.input.read()
    await run.output.show(_events(_text("done"), _ANSWERED))
    assert await run.input.read() is None
    run.output.report()
    assert "refused" not in run.err.getvalue()


async def test_only_the_text_of_the_step_that_answered_reaches_standard_output() -> None:
    """A sub-agent's note and usage are shown by a call of their own while the reply streams."""
    run = _Run()
    midway = asyncio.Event()
    noted = asyncio.Event()

    async def reply() -> AsyncIterator[Json]:
        yield _text("cut off")
        yield {"type": "stop", "reason": "truncated"}
        yield _text("let me look")
        yield _call("python")  # a step that acts ends with no stop: its call and result end it
        yield _RESULT
        yield _text("the answer ")
        midway.set()
        await noted.wait()
        yield {"type": "thinking", "text": "hmm"}
        yield _text("is 42")
        yield _ANSWERED

    showing = asyncio.create_task(run.output.show(reply()))
    await asyncio.wait_for(midway.wait(), 5)
    await run.output.show(
        _events({"type": "note", "text": "agent explore-1 ended"}, {"type": "usage", "input_tokens": 3})
    )
    noted.set()
    await asyncio.wait_for(showing, 5)
    assert run.out.getvalue() == "the answer is 42\n"
    said = run.err.getvalue()
    assert "python" in said and "agent explore-1 ended" in said and "stopped: truncated" in said
    assert "let me look" not in said and "cut off" not in said


@pytest.mark.parametrize("reason", ["truncated", "silent", "refused", "undecodable"])
async def test_a_run_with_no_answer_writes_nothing_to_standard_output(reason: str) -> None:
    run = _Run()
    await run.input.read()
    await run.output.show(_events(_text("half"), {"type": "stop", "reason": reason}))
    with pytest.raises(Exception, match=f"`{reason}`") as raised:
        await run.input.read()
    assert raised.value.kind == "unanswered" and reason in raised.value.message
    assert run.out.getvalue() == ""


async def test_the_task_is_given_once_and_only_when_the_composition_has_settled() -> None:
    run = _Run()
    run.settled.clear()
    reading = asyncio.create_task(run.input.read())
    await asyncio.sleep(0)
    assert not reading.done()  # an extension may still be loading
    run.settled.set()
    assert await asyncio.wait_for(reading, 5) == "the task"
    with pytest.raises(Exception, match="no answer"):  # a restarted chat row reads again
        await run.input.read()


async def test_a_read_cancelled_before_the_task_was_handed_out_still_gives_it() -> None:
    run = _Run()
    run.settled.clear()
    reading = asyncio.create_task(run.input.read())
    await asyncio.sleep(0)
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    run.settled.set()
    assert await run.input.read() == "the task"


async def test_read_waits_while_a_sub_agent_runs() -> None:
    run = _Run()
    roster = _Roster()
    take = run.frame.hand(roster)
    await run.input.read()
    await run.output.show(_events(_text("done"), _ANSWERED))
    roster.count = 1
    reading = asyncio.create_task(run.input.read())
    await asyncio.sleep(0.01)
    assert not reading.done()
    roster.say(1)  # another started as one ended: still one
    await asyncio.sleep(0.01)
    assert not reading.done()
    roster.say(0)
    assert await asyncio.wait_for(reading, 5) is None
    take()
    assert roster.heard == []  # nothing is left watching


async def test_read_stops_waiting_when_the_roster_is_taken_away() -> None:
    """The agents row leaving (it stops its children) takes the roster with it."""
    run = _Run()
    take = run.frame.hand(_Roster(1))
    await run.input.read()
    await run.output.show(_events(_ANSWERED))
    reading = asyncio.create_task(run.input.read())
    await asyncio.sleep(0.01)
    assert not reading.done()
    take()
    assert await asyncio.wait_for(reading, 5) is None


async def test_nothing_interrupts_or_closes_a_headless_run() -> None:
    run = _Run()
    waiting = [asyncio.create_task(run.input.interrupted()), asyncio.create_task(run.input.closed())]
    done, _ = await asyncio.wait(waiting, timeout=0.01)
    assert not done
    for task in waiting:
        task.cancel()
    await asyncio.gather(*waiting, return_exceptions=True)


def test_the_frame_takes_what_rows_push_and_shows_nothing() -> None:
    frame = HeadlessFrame()
    frame.status("jail", "unjailed", "!")()
    frame.commands(lambda: [])()


async def test_the_history_holds_what_the_app_would_have_recorded(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    async with History(str(path)) as history:
        run = _Run(history=history)
        await run.input.read()
        await run.output.show(_events(_text("the "), _text("answer"), _call("python"), _RESULT, _ANSWERED))
        await run.output.notice("something failed")
    kept = [json.loads(line) for line in path.read_text().splitlines()]
    assert kept == [
        {"type": "user", "text": "the task"},
        _text("the answer"),
        _call("python"),
        _RESULT,
        _ANSWERED,
        {"type": "reply_end"},
        {"type": "noted", "text": "error: something failed", "kind": "failure"},
    ]


async def test_a_reply_cancelled_part_way_is_in_the_history(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"

    async def endless() -> AsyncIterator[Json]:
        yield _text("so far")
        await asyncio.Event().wait()

    async with History(str(path)) as history:
        run = _Run(history=history)
        showing = asyncio.create_task(run.output.show(endless()))
        await asyncio.sleep(0.01)
        showing.cancel()
        await asyncio.gather(showing, return_exceptions=True)
    assert [json.loads(line)["type"] for line in path.read_text().splitlines()] == ["text", "reply_end"]


async def test_a_history_that_could_not_be_trimmed_is_said_and_still_kept(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    async with History(str(path)) as history:
        history.warning = "history can't be trimmed: the disk is full"
        run = _Run(history=history)
        await run.input.read()
    assert run.err.getvalue() == "history can't be trimmed: the disk is full\n"
    assert [json.loads(line)["type"] for line in path.read_text().splitlines()] == ["noted", "user"]


async def test_a_history_that_cannot_be_written_is_said_once(tmp_path: Path) -> None:
    async with History(str(tmp_path)) as history:  # a directory: every write fails
        run = _Run(history=history)
        await run.input.read()
        await run.output.show(_events(_text("done"), _ANSWERED))
    assert run.err.getvalue().count("history can't be read") == 1 and run.out.getvalue() == "done\n"


class _Lifecycle:
    def __init__(self) -> None:
        self.heard: list[Callable[[Any], None]] = []

    def add(self, fn: Callable[[Any], None]) -> Callable[[], None]:
        self.heard.append(fn)
        return lambda: self.heard.remove(fn)


class _Loader:
    async def settle(self) -> None:
        return None


class _Event:
    def __init__(self, kind: str, fiber: str, error: str | None = None) -> None:
        self.kind, self.fiber, self.error = kind, fiber, error


async def test_the_row_says_a_failed_row_and_lists_its_refusals_when_it_leaves(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The run ending any other way (cancelled, a bug) still lists what was refused."""
    lifecycle = _Lifecycle()

    @component(provide=(LIFECYCLE, LOADER), name="host")
    def host(ctx: Context, config: None) -> None:
        ctx.set(LIFECYCLE, lifecycle)
        ctx.set(LOADER, _Loader())

    rt = Runtime()
    rt.root.use(host)
    row = rt.root.use(headless, {"task": "go", "allow": lambda: False, "history": None})
    assert isinstance(row, Fiber)
    await rt.settle()
    assert row.outcome is None
    output = cast(HeadlessOutput, rt.root.get(OUTPUT))
    await output.confirm(_PYTHON)
    (hear,) = lifecycle.heard
    hear(_Event("active", "python"))
    hear(_Event("failed", "python", "no bwrap"))
    hear(_Event("failed", "agents/general-1/python", "a child's own"))
    reading = asyncio.ensure_future(cast(HeadlessInput, rt.root.get(INPUT)).read())
    assert await asyncio.wait_for(reading, 5) == "go"
    await rt.shutdown()
    said = capsys.readouterr()
    assert said.out == ""
    assert said.err.count("- Run this python code (1 line)?") == 1
    assert "python failed: no bwrap" in said.err and "a child's own" not in said.err
    assert "reloaded" not in said.err and lifecycle.heard == []


@pytest.mark.parametrize("allow", [True, "yes"])
async def test_a_headless_row_a_file_could_have_written_is_not_up(allow: object) -> None:
    """What a `--patch` naming the component itself could say: the row fails, and binds no
    `output` that would answer yes."""

    @component(provide=(LIFECYCLE, LOADER), name="host")
    def host(ctx: Context, config: None) -> None:
        ctx.set(LIFECYCLE, _Lifecycle())
        ctx.set(LOADER, _Loader())

    rt = Runtime()
    rt.root.use(host)
    row = rt.root.use(headless, {"task": "go", "allow": allow})
    assert isinstance(row, Fiber)
    await rt.settle()
    assert "only `bh-02 run --allow-all` allows" in str(row.outcome) and rt.root.get(OUTPUT) is None
    await rt.shutdown()


async def test_the_agents_row_of_a_headless_run_hands_the_frame_the_roster() -> None:
    roster, frame = _Roster(1), HeadlessFrame()

    @component(provide=(ROSTER, FRAME), name="rows")
    def rows(ctx: Context, config: None) -> None:
        ctx.set(ROSTER, roster)
        ctx.set(FRAME, frame)

    rt = Runtime()
    rt.root.use(rows)
    handed = rt.root.use(headless_agents)
    assert isinstance(handed, Fiber)
    await rt.settle()
    waiting = asyncio.create_task(frame.idle())
    await asyncio.sleep(0.01)
    assert not waiting.done()
    roster.say(0)
    await asyncio.wait_for(waiting, 5)
    await rt.shutdown()
    assert roster.heard == []
