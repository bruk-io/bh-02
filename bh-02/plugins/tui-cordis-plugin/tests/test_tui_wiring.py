"""The rows driven by hand (what each registers, on a real frame) and, for what a row provides,
booted for real, headless, under a runtime."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from bh_02_keys import APPROVAL, FRAME, INPUT, LIFECYCLE, LOADER, MODELS, OUTPUT, RUNNER, SESSION
from cordis import Component, Context, Key, Runtime, component
from cordis.testing import drive
from cordis_helpers import Hooks
from tui_cordis_plugin import (
    BhApp,
    Frame,
    History,
    ModelField,
    StatusConfig,
    TuiConfig,
    TuiInput,
    TuiOutput,
    grades,
    render,
    status,
    ui,
    wiring,
)

_CONFINED = {"fs_write": "enforced", "network": "enforced"}


class _Start:
    """A start the runner tells: its grades and its notice."""

    def __init__(self, report: Mapping[str, str], notice: str = "") -> None:
        self._report = report
        self._notice = notice

    def report(self) -> Mapping[str, str]:
        return self._report

    def notice(self) -> str:
        return self._notice


class _Runner:
    """The `runner` value's grades before any start and its `on_start`, a start told by hand
    (`started`)."""

    def __init__(self, report: Mapping[str, str], notice: str = "") -> None:
        self._report = report
        self._notice = notice
        self.watches: list[Any] = []

    def report(self) -> Mapping[str, str]:
        return self._report

    def notice(self) -> str:
        return self._notice

    def on_start(self, watch: Any) -> Any:
        self.watches.append(watch)
        return lambda: self.watches.remove(watch)

    def started(self, start: _Start) -> None:
        self._report = start.report()
        for watch in tuple(self.watches):
            watch(start)


class _Rule:
    """The `approval` rule's `confined`: read from the runner's grades, as the real one is."""

    def __init__(self, runner: _Runner) -> None:
        self._runner = runner

    @property
    def confined(self) -> bool:
        report = self._runner.report()
        return report.get("fs_write") == "enforced" and report.get("network") == "enforced"


class _Output:
    """The `output` value's `show`: the events it was given, drained."""

    def __init__(self) -> None:
        self.shown: list[Mapping[str, Any]] = []

    async def show(self, events: AsyncIterator[Mapping[str, Any]]) -> None:
        self.shown += [event async for event in events]


@dataclass
class _Entry:
    id: str
    config: dict[str, Any]
    disabled: bool = False


class _Loader:
    """The loader's `entries()` and `status()`: the model row up, choosing `haiku`."""

    def entries(self) -> Sequence[Any]:
        return [_Entry("model", {"default": "haiku"})]

    def status(self) -> Mapping[str, str]:
        return {"model": "active"}


class _Models:
    """The `models` value's `current`: haiku, on Claude Code."""

    def current(self) -> Mapping[str, str]:
        return {"name": "haiku", "provider": "claude-code"}


@dataclass(frozen=True)
class _Sessions:
    current: str = ""
    resumed: bool = False


def _providing(key: Key[Any, Any], value: object) -> Component[None]:
    """A row that provides `key` as `value`."""

    @component(provide=(key,), name=f"given:{key.name}")
    def given(ctx: Context, config: None) -> None:
        ctx.set(key, value)

    return given


async def _up_with_the_app(rt: Runtime, hooks: Hooks[Any], config: TuiConfig) -> Any:
    """The ui row mounted over the host's lifecycle hooks; its fiber once everything settled."""
    rt.root.use(_providing(LIFECYCLE, hooks))
    row: Any = rt.root.use(ui, config)
    await rt.settle()
    assert row.outcome is None
    return row


async def test_the_app_row_binds_input_output_and_frame_from_the_app_it_runs() -> None:
    rt, hooks = Runtime(), Hooks[Any]()
    row = await _up_with_the_app(rt, hooks, TuiConfig(headless=True))
    input, output, frame = rt.root.get(INPUT), rt.root.get(OUTPUT), rt.root.get(FRAME)
    assert isinstance(input, TuiInput) and isinstance(output, TuiOutput) and isinstance(frame, Frame)
    assert list(hooks) == [output.lifecycle]  # it hears the composition change
    assert frame.fields() == {}  # no usage yet

    async def events() -> AsyncIterator[Mapping[str, Any]]:
        yield {"type": "usage", "input_tokens": 5, "output_tokens": 2}

    await output.show(events())
    assert frame.fields() == {"usage": "5 in · 2 out"}  # the usage field is the output's own
    row.retire()
    await row
    assert frame.fields() == {} and list(hooks) == []
    assert await asyncio.wait_for(input.read(), 60) is None  # the app ran only while the row was up
    await rt.shutdown()


async def test_with_a_history_the_app_row_enters_it_first_then_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text(
        '{"type": "user", "text": "hi"}\n{"type": "usage", "input_tokens": 5, "output_tokens": 2}\n'
    )
    async with History(str(path)) as history:
        assert history.recorded[0] == {"type": "user", "text": "hi"}  # entering reads it
    order: list[str] = []
    entering, leaving, app_running = History.__aenter__, History.__aexit__, wiring.running

    async def entered(history: History) -> History:
        order.append("history entered")
        return await entering(history)

    async def left(history: History, *exc: object) -> None:
        order.append("history left")
        await leaving(history, *exc)

    @contextlib.asynccontextmanager
    async def noted(app: BhApp, *, headless: bool = False) -> AsyncIterator[BhApp]:
        order.append("app entered")
        async with app_running(app, headless=headless) as shown:
            yield shown
        order.append("app left")

    monkeypatch.setattr(History, "__aenter__", entered)
    monkeypatch.setattr(History, "__aexit__", left)
    monkeypatch.setattr(wiring, "running", noted)
    rt = Runtime()
    row = await _up_with_the_app(rt, Hooks[Any](), TuiConfig(headless=True, history=str(path)))
    frame = rt.root.get(FRAME)
    assert isinstance(frame, Frame)
    assert frame.fields() == {"usage": "5 in · 2 out"}  # the usage field starts from the history
    row.retire()
    await row
    assert frame.fields() == {}
    # the app draws the history and records to it, so the history outlives it
    assert order == ["history entered", "app entered", "app left", "history left"]
    await rt.shutdown()


async def test_the_status_row_pushes_the_session_and_the_model_and_hears_the_model_row() -> None:
    frame, hooks = Frame(lambda message: True), Hooks[Any]()
    sessions = _Sessions("20260923-011910-58d9", resumed=True)
    driven = await drive(
        status,
        StatusConfig(),
        loader=_Loader(),
        models=_Models(),
        session=sessions,
        frame=frame,
        lifecycle=hooks,
    )
    assert driven.raised is None
    assert frame.forms() == {
        "session": ("20260923-011910-58d9 (resumed)", "58d9 ↻"),
        "model": ("haiku (claude-code)", "haiku"),
    }
    (heard,) = hooks
    assert isinstance(getattr(heard, "__self__", None), ModelField)  # moved by its row's events
    await driven.revert()
    assert frame.fields() == {} and list(hooks) == []


async def test_with_no_session_the_status_row_shows_no_session_field() -> None:
    frame = Frame(lambda message: True)
    driven = await drive(
        status,
        StatusConfig(),
        loader=_Loader(),
        models=_Models(),
        session=_Sessions(),
        frame=frame,
        lifecycle=Hooks[Any](),
    )
    assert driven.raised is None
    assert list(frame.fields()) == ["model"]  # the model field alone
    await driven.revert()


async def test_the_grades_row_shows_each_start_s_grades_and_tells_a_new_notice_once() -> None:
    """The jail field is the runner's last start's grades, as the `approval` rule counts them: a
    Python process started again in place (no row reloading) moves it. A start's notice (a
    Linux jail's paths held with a mount the host can undo) is a note in the conversation, once
    for as long as it reads the same: the extensions process's start says what the Python
    process's did."""
    frame, output = Frame(lambda message: True), _Output()
    runner = _Runner({"fs_write": "unenforced"})
    driven = await drive(grades, runner=runner, approval=_Rule(runner), frame=frame, output=output)
    try:
        assert driven.raised is None
        assert frame.fields() == {"jail": "unjailed fs_write ✗"}  # before any start: the runner's
        held = "The jail keeps inputs from reading /w/private.txt"
        runner.started(_Start(_CONFINED, held))
        assert frame.fields() == {"jail": render.jail_forms(True, _CONFINED)[0]}
        assert frame.fields()["jail"] == "jailed fs_write ✓ network ✓"
        runner.started(_Start(_CONFINED, held))  # the extensions process: the same notice
        runner.started(_Start({**_CONFINED, "network": "best_effort"}))  # nothing to say
        assert frame.fields()["jail"].startswith("unjailed")
        await asyncio.sleep(0.01)
        assert output.shown == [{"type": "note", "text": held}]
    finally:
        await driven.revert()
    assert frame.fields() == {} and runner.watches == []


async def test_the_grades_row_tells_what_a_runner_says_before_any_start() -> None:
    """A runner that can jail nothing here says so (`runner:confined` off Linux, or with no
    `bwrap`) before the first input, as a note, with the bar unjailed."""
    said = "runner:confined cannot jail here: use `runner:unconfined` (or `bh-02 --no-jail`)"
    frame, output = Frame(lambda message: True), _Output()
    runner = _Runner({"fs_write": "unenforced"}, said)
    driven = await drive(grades, runner=runner, approval=_Rule(runner), frame=frame, output=output)
    try:
        assert driven.raised is None
        await asyncio.sleep(0.01)
        assert output.shown == [{"type": "note", "text": said}]
    finally:
        await driven.revert()


async def test_the_app_row_under_a_runtime_and_a_row_over_frame_leaving_first() -> None:
    """Booted for real (headless): the ports and frame are bound, a row that registers a status
    field shows in the app, and retiring the ui unbinds everything and ends its input."""

    runner = _Runner({"fs_write": "unenforced"})
    rt = Runtime()
    for key, value in (
        (RUNNER, runner),
        (APPROVAL, _Rule(runner)),
        (LOADER, _Loader()),
        (MODELS, _Models()),
        (SESSION, _Sessions("20260924-1")),
    ):
        rt.root.use(_providing(key, value))
    app_row = await _up_with_the_app(rt, Hooks[Any](), TuiConfig(headless=True))
    rt.root.use(status)
    rt.root.use(grades)
    await rt.settle()
    frame = rt.root.get(FRAME)
    assert isinstance(frame, Frame)
    assert frame.fields() == {
        "session": "20260924-1",
        "jail": "unjailed fs_write ✗",
        "model": "haiku (claude-code)",
    }
    input = rt.root.get(INPUT)
    assert isinstance(input, TuiInput)
    reading = asyncio.ensure_future(input.read())
    app_row.retire()
    await app_row
    await rt.settle()
    assert await asyncio.wait_for(reading, 60) is None
    assert rt.root.get(FRAME) is None and frame.fields() == {}  # status left before the app
    await rt.shutdown()
