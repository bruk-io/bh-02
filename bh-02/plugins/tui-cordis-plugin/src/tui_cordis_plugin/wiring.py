"""The rows: the app as `input`, `output` and `frame` (`output.confirm` asks in a modal); the
rows that answer in its place when nobody is at the keyboard (`headless`, `headless_agents`);
and the rows that push into the app's frame: the status bar's fields (the session and the model,
and the runner's grades) and the palette's commands."""

import asyncio
import sys
from collections.abc import AsyncIterator, Iterator

from bh_02_keys import (
    APPROVAL,
    COMMANDS,
    FRAME,
    INPUT,
    LIFECYCLE,
    LOADER,
    MODELS,
    OUTPUT,
    ROSTER,
    RUNNER,
    SESSION,
)
from cordis import Context, Inverse, component
from cordis_helpers import configured, held, lost, require, while_up
from tui_cordis_plugin import frame, render
from tui_cordis_plugin.app import BhApp, running
from tui_cordis_plugin.headless import (
    HeadlessConfig,
    HeadlessFrame,
    HeadlessInput,
    HeadlessOutput,
    Roster,
    Rostered,
    Settles,
)
from tui_cordis_plugin.history import History, Replay, replayable
from tui_cordis_plugin.ports import TuiInput, TuiOutput
from tui_cordis_plugin.status import (
    Changes,
    CommandSink,
    CommandSource,
    Confinement,
    Entries,
    GradesField,
    ModelField,
    ModelSource,
    Notes,
    Running,
    Starts,
    StatusConfig,
    StatusSink,
    TuiConfig,
)

__all__ = ["grades", "headless", "headless_agents", "palette", "status", "ui"]


@component(inject=(LIFECYCLE,), provide=(INPUT, OUTPUT, FRAME))
async def ui(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    """Fills a `ui` row: `use = "tui:ui"`. Depends on its config and the host's lifecycle events
    alone, so no reload elsewhere ever restarts the app (and loses the chat view). Runs the app
    on cordis's loop for as long as the row is up, and notes the composition changing (a reload,
    a failure). With `history` configured, the app draws that file again (its last `replay`
    entries) and keeps what it shows there, and the status bar's `usage` starts from the usage
    it holds."""
    settings = configured(config, TuiConfig, "ui")
    changes = require(ctx[LIFECYCLE], Changes, "ui: lifecycle")
    history: History | None = None
    replay: Replay | None = None
    used = frame.Usage()
    if settings.history:
        kept, leave_history = await held(History(settings.history, settings.replay))
        yield leave_history
        history = kept
        replay = replayable(history.recorded, settings.replay)
        used = frame.total_usage(history.recorded)  # the session's, not only this run's
    app = running(BhApp(history=history, replay=replay), headless=settings.headless)
    shown, leave_app = await held(app)
    yield leave_app
    output = TuiOutput(shown.post_message, shown.bridge, shown.frame.status, used)
    yield output.usage_field()
    yield changes.add(output.lifecycle)
    ctx.set(INPUT, TuiInput(shown.bridge))
    ctx.set(OUTPUT, output)
    ctx.set(FRAME, shown.frame)


@component(inject=(LIFECYCLE, LOADER), provide=(INPUT, OUTPUT, FRAME))
async def headless(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    """Fills a `ui` row when nobody is at the keyboard: `use = "tui:headless"`, which `bh-02 run`
    puts over the layers with the task, its allowance and the session's history. The answer goes
    to standard output and everything else to standard error; every question is answered by the
    allowance, and what was refused is listed however the run ends."""
    settings = configured(config, HeadlessConfig, "ui")
    changes = require(ctx[LIFECYCLE], Changes, "ui: lifecycle")
    loader = require(ctx[LOADER], Settles, "ui: loader")
    history: History | None = None
    if settings.history:
        kept, leave_history = await held(History(settings.history))
        yield leave_history
        history = kept
    output = HeadlessOutput(settings.allow, sys.stdout, sys.stderr, history)
    yield output.report
    yield changes.add(output.lifecycle)
    frame = HeadlessFrame()
    ctx.set(INPUT, HeadlessInput(settings.task, output, loader.settle, frame.idle))
    ctx.set(OUTPUT, output)
    ctx.set(FRAME, frame)


@component(inject=(ROSTER, FRAME))
def headless_agents(ctx: Context, config: object) -> Iterator[Inverse]:
    """Hands the headless row the roster of sub-agents it waits on before the run ends
    (`use = "tui:headless_agents"`). A row of its own: the agents row depends on `output`, so the
    headless row can't depend on `roster`."""
    roster: Roster = require(ctx[ROSTER], Roster, "headless-agents: roster")
    frame = require(ctx[FRAME], Rostered, "headless-agents: frame")
    yield frame.hand(roster)


@component(inject=(LOADER, MODELS, SESSION, FRAME, LIFECYCLE))
def status(ctx: Context, config: object) -> Iterator[Inverse]:
    """The status bar's session and model fields (`use = "tui:status"`): the running session's
    id (with its short form for a narrow bar), and the model. Usage is the output's own field,
    the runner's grades the `grades` row's.

    It depends on nothing a restart replaces, so it never reloads with `/clear` or `/model`. The
    model field hears the composition change, so a `/model` (which reloads the model row, not
    this one) shows the new model, `starting…` until it is up: it asks `models` (which never
    reloads) which model and provider the model row names, never `model` itself, which a switch
    replaces."""
    settings = configured(config, StatusConfig, "status")
    loader = require(ctx[LOADER], Entries, "status: loader")
    models = require(ctx[MODELS], ModelSource, "status: models")
    session = require(ctx[SESSION], Running, "status: session")
    sink = require(ctx[FRAME], StatusSink, "status: frame")
    changes = require(ctx[LIFECYCLE], Changes, "status: lifecycle")
    if session.current:
        shown = render.session_forms(session.current, resumed=session.resumed)
        yield sink.status("session", *shown)
    field = ModelField(sink.status, loader, settings.model_row, models.current)
    yield field.show()
    yield changes.add(field.lifecycle)


@component(inject=(RUNNER, APPROVAL, FRAME, OUTPUT))
def grades(ctx: Context, config: object) -> Iterator[Inverse]:
    """The status bar's `jail` field (`use = "tui:grades"`): the grades of the runner's last
    start, and whether the `approval` rule counts them as confined. A row of its own over the
    runner, which tells it each start: it never reloads with `/clear`, and follows a Python
    process started again in place. What a start says the person should know (on Linux, the
    paths its jail holds with a mount the host can undo) is shown once as a note, and so is the
    runner's own notice before any start: `runner:confined` on a host it cannot jail (not Linux,
    no `bwrap`) says so, and to use `runner:unconfined` or `--no-jail`, before the first input."""
    runner = require(ctx[RUNNER], Starts, "grades: runner")
    approval = require(ctx[APPROVAL], Confinement, "grades: approval")
    sink = require(ctx[FRAME], StatusSink, "grades: frame")
    output = require(ctx[OUTPUT], Notes, "grades: output")
    notes: asyncio.Queue[str] = asyncio.Queue()

    async def tell() -> None:
        while True:
            await output.show(render.noted(await notes.get()))

    # an `output` that fails to show can't say so itself (the app owns the terminal): `lost`
    # records it on the row
    yield while_up(tell(), lost(ctx))
    if (
        before := runner.notice()
    ):  # what is known before a start is said before one (a runner that can jail nothing here)
        notes.put_nowait(before)
    field = GradesField(sink.status, approval, runner.report(), notes.put_nowait)
    yield field.show()
    yield runner.on_start(field.started)


@component(inject=(COMMANDS, FRAME))
def palette(ctx: Context, config: object) -> Iterator[Inverse]:
    """Offers the commands broker's commands in the palette (Ctrl-P): `use = "tui:palette"`.

    It pushes `commands.specs` itself, which the palette reads each time it opens, so a
    command a row registers later is offered with no reload of this row.
    """
    commands = require(ctx[COMMANDS], CommandSource, "palette: commands")
    sink = require(ctx[FRAME], CommandSink, "palette: frame")
    yield sink.commands(commands.specs)
