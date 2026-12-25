"""The row: the model's own extensions, loaded while bh-02 runs."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol, runtime_checkable

from bh_02_keys import APPROVAL, COMMANDS, FRAME, OUTPUT, RUNNER, SYSTEM, TOOLS
from cordis import Context, Inverse, component
from cordis_helpers import configured, require
from extensions_cordis_plugin.host import (
    Commands,
    Confirm,
    Extensions,
    ExtensionsConfig,
    Frame,
    Rule,
    Runner,
    System,
    Tools,
)

__all__ = ["process"]


@runtime_checkable
class _Runs(Runner, Protocol):
    """The `runner` value as the extensions row uses it: a start, whether it is released, and
    the worker's stop asked on `/release` (CONTRACTS.md: runner)."""

    def on_release(self, stop: Callable[[], Awaitable[str]]) -> Callable[[], None]: ...


@component(inject=(RUNNER, COMMANDS, FRAME, SYSTEM, TOOLS, APPROVAL, OUTPUT))
async def process(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    """Fills an `extensions` row: `use = "extensions:process"`. Watches the project's
    extensions directory and loads what the model writes there into a worker the runner starts,
    each at once when the `approval` rule says it runs unasked (a runner that confines it), else
    on the person's yes (`output.confirm`); tells the model how (a `system` section). On
    `/release` it stops its own worker (`runner.on_release`). Provides nothing: what the
    extensions add goes into `commands`, `frame`, `system` and `tools` (a tool's calls run in the
    worker, each decided by the `approval` rule as an input is), each entry with its remover, so
    the row leaving takes every one of them back."""
    settings = configured(config, ExtensionsConfig, "extensions")
    runner = require(ctx[RUNNER], _Runs, "extensions: runner")
    system = require(ctx[SYSTEM], System, "extensions: system")
    running = Extensions(
        runner,
        require(ctx[COMMANDS], Commands, "extensions: commands"),
        require(ctx[FRAME], Frame, "extensions: frame"),
        system,
        require(ctx[TOOLS], Tools, "extensions: tools"),
        require(ctx[APPROVAL], Rule, "extensions: approval"),
        require(ctx[OUTPUT], Confirm, "extensions: output"),
        settings,
    )
    await running.__aenter__()

    async def leave() -> None:
        await running.__aexit__(None, None, None)

    yield leave
    yield runner.on_release(running.stopped)
    yield system.add("extensions", running.section)
