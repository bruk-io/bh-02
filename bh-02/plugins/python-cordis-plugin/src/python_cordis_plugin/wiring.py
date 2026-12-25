"""The rows: `held-names`, which keeps the names a python row held across its restart, and the
python tool: a persistent Python process the runner starts and the `python(code)` tool that sends
it inputs, registered with `tools`, with what the model is told about it added to `system`, and the
process's stop registered for `/release`."""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from typing import Any, Protocol, runtime_checkable

from bh_02_keys import ACCESS, APPROVAL, CARRIED, HELD_NAMES, RUNNER, SYSTEM, TOOLS, TRANSCRIPT
from cordis import Context, Inverse, component
from cordis_helpers import configured, held, require
from python_cordis_plugin.client import (
    Access,
    Calls,
    HeldNames,
    Keeper,
    PythonProcess,
    PythonProcessConfig,
    Rule,
    Runner,
)
from python_cordis_plugin.python import PYTHON, shown_call

__all__ = ["names", "tool"]


@runtime_checkable
class _Releases(Protocol):
    """What the python row needs of the `runner` value besides a start (CONTRACTS.md: runner): its
    stop asked on `/release`, and its remover back."""

    def on_release(self, stop: Callable[[], Awaitable[str]]) -> Callable[[], None]: ...


@runtime_checkable
class _Runs(Runner, _Releases, Protocol):
    """The `runner` value as the python row uses it: a start, the grades, and `/release`."""


@runtime_checkable
class _Tools(Calls, Protocol):
    """What the python row needs of the `tools` value (CONTRACTS.md: tools): a tool registered,
    and its remover back; and the other tools, offered to an input as functions (`Calls`)."""

    def register(
        self,
        spec: Mapping[str, Any],
        run: Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]],
        *,
        runs: str = ...,
        show: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = ...,
        seconds: float = ...,
        end: Callable[[], None] | None = ...,
    ) -> Callable[[], None]: ...


@runtime_checkable
class _Sections(Protocol):
    """What the python row needs of the `system` value (CONTRACTS.md: system): a named section
    added, and its remover back."""

    def add(self, name: str, section: Callable[[], str]) -> Callable[[], None]: ...


@runtime_checkable
class _Keeps(Protocol):
    """What the python row needs of the `carried` value (CONTRACTS.md: carried): a function
    added, and its remover back."""

    def add(self, fn: Callable[[], str]) -> Callable[[], None]: ...


@component(inject=(TRANSCRIPT,), provide=(HELD_NAMES,))
def names(ctx: Context, config: object) -> None:
    """Fills a `held-names` row: `use = "python:names"`. Binds `held-names`, where a python row
    that leaves puts the names its namespace held and the next one takes them, so that after
    `/restart python` the model is told which are gone. It depends on `transcript` so that a new
    conversation (`/clear`), which has nothing to be told, starts with none."""
    ctx.set(HELD_NAMES, HeldNames())


@component(inject=(RUNNER, APPROVAL, TOOLS, SYSTEM, ACCESS, CARRIED))
async def tool(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    """Fills a `python` row: `use = "python:tool"`. Starts a persistent Python process in the
    runner and registers the `python(code)` tool with `tools` (each call runs as an input in it;
    the loop asks the `approval` rule first, shown as its code), and adds what the model is told
    about it, its REPL and where it runs, as the `system` section `python`, read each time the
    prompt is. bh-02's other tools are functions in the namespace (`tools.NAME(...)`), each call
    one makes run as the model's own are (`tools.call`). Before an input's own Python opens a
    file in the project, the worker asks `access` about it, when a row is asking about that kind
    of opening (read, write), and a refusal stops the open. An input that runs past the row's
    `seconds` is asked about by the loop, and ended (`PythonProcess.end_input`) when it may not go
    on. On `/release` the row stops its own
    process (`runner.on_release`); the next input starts it again.

    Adds to `carried` what /compact says of the namespace (`PythonProcess.carried`: its names, by
    type and size, from the listing the last input brought), so the model is told it after the
    summary; /compact keeps this row, so the namespace stays.

    Reads `held-names` (the `names` row) with `get`, not `inject`: a composition without that row,
    a sub-agent's among them, runs the tool all the same, and a restart there says nothing of the
    names the old row held.

    Depends on the runner, the rule and the four brokers, none of which reload, so swapping the
    model or the ui keeps the namespace, and so does a reload of the loop; swapping the runner
    starts a new process, which is the honest thing for a new runner to mean. A restart
    (`/clear`) registers the same tool again, so the loop reloads with nothing."""
    settings = configured(config, PythonProcessConfig, "python")
    runner = require(ctx[RUNNER], _Runs, "python: runner")
    approval = require(ctx[APPROVAL], Rule, "python: approval")
    tools = require(ctx[TOOLS], _Tools, "python: tools")
    system = require(ctx[SYSTEM], _Sections, "python: system")
    access = require(ctx[ACCESS], Access, "python: access")
    carried = require(ctx[CARRIED], _Keeps, "python: carried")

    def keeper() -> Keeper | None:
        found = ctx.get(HELD_NAMES)
        return None if found is None else require(found, Keeper, "python: held-names")

    process = PythonProcess(runner, settings, access, rule=approval, tools=tools, keeper=keeper)
    started, leave = await held(process)
    yield leave
    yield runner.on_release(started.stopped)
    yield tools.register(
        PYTHON, started.call, show=shown_call, seconds=settings.seconds, end=started.end_input
    )
    yield system.add("python", started.instructions)
    yield carried.add(started.carried)
