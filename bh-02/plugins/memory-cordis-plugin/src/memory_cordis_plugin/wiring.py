"""The rows: memory, provided under `memory`, which adds what loads at launch to the system prompt
(`system.add`) and offers `/memory`; what loads on demand for the files an input opened, added
to `asides`; and auto memory, a section of the system prompt for each conversation, and the
`memory` tool that keeps it."""

from collections.abc import Awaitable, Callable, Iterator, Mapping
from functools import partial
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from bh_02_keys import ACCESS, ASIDES, COMMANDS, HOST, MEMORY, SYSTEM, TOOLS, TRANSCRIPT
from cordis import Context, Inverse, component
from cordis_helpers import configured, require
from memory_cordis_plugin.auto import AutoMemory
from memory_cordis_plugin.directory import call
from memory_cordis_plugin.keeping import MEMORY as MEMORY_TOOL
from memory_cordis_plugin.listing import SPEC, listing
from memory_cordis_plugin.memory import Memory, MemoryConfig
from memory_cordis_plugin.touch import Asides, OnTouch, Transcript
from memory_cordis_plugin.touch import Memory as Touched

__all__ = ["auto", "files", "on_touch"]


@runtime_checkable
class _System(Protocol):
    """What the memory row needs of the `system` value (CONTRACTS.md: system): a section added
    to the prompt, and its remover back."""

    def add(self, name: str, section: Callable[[], str]) -> Callable[[], None]: ...


@runtime_checkable
class _Host(Protocol):
    """What the memory rows need of the `host` value (CONTRACTS.md: host): the project's auto
    memory directory, which the jail lets an input write ('' for none)."""

    @property
    def auto_memory(self) -> str: ...


@runtime_checkable
class _Tools(Protocol):
    """What the auto memory row needs of the `tools` value (CONTRACTS.md: tools): a tool
    registered, and its remover back."""

    def register(
        self,
        spec: Mapping[str, Any],
        run: Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]],
        *,
        runs: str = ...,
    ) -> Callable[[], None]: ...


@runtime_checkable
class _Registrar(Protocol):
    """What a row that offers commands needs of the `commands` value (CONTRACTS.md: commands)."""

    def register(
        self, spec: Mapping[str, Any], run: Callable[[str], Awaitable[Any]]
    ) -> Callable[[], None]: ...


@component(inject=(SYSTEM, COMMANDS, HOST), provide=(MEMORY,))
def files(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills a `memory` row: `use = "memory:files"`. Claude Code's memory: the CLAUDE.md files
    (and AGENTS.md, imports and rules) that load at launch, a section of the system prompt read
    fresh before each message the model reads; and `/memory`, which lists them, the auto memory
    index among them. It depends on `system`, `commands` and `host`, none of which a new
    conversation reloads."""
    settings = configured(config, MemoryConfig, "memory")
    system = require(ctx[SYSTEM], _System, "memory: system")
    commands = require(ctx[COMMANDS], _Registrar, "memory: commands")
    host = require(ctx[HOST], _Host, "memory: host")
    found = Memory(settings, host.auto_memory)
    ctx.set(MEMORY, found)
    yield system.add("memory", found.text)

    async def run(args: str) -> str:
        root, home = found.places()
        return listing(found.listed(), root, home, found.instruction_files)

    yield commands.register(SPEC, run)


@runtime_checkable
class _Access(Protocol):
    """What the on-touch row needs of the `access` value (CONTRACTS.md: access): a function asked
    before a file is written, and its remover back."""

    def before_write(self, fn: Callable[[str], str | None]) -> Callable[[], None]: ...


@component(inject=(MEMORY, ASIDES, TRANSCRIPT, ACCESS))
def on_touch(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills an `on-touch` row: `use = "memory:on_touch"`. After each input, what loads on demand
    for the files it opened (a subdirectory's CLAUDE.md, a rule whose `paths` match) goes to the
    model as an aside to its result, each once a conversation (`OnTouch`). Before a write (`access`), a file
    covered by what it has not told yet is refused until it has been, so those instructions arrive
    before the file changes. It depends on `transcript` for
    its lifetime and what it says: a new conversation (`/clear`) starts a new row, which tells
    each again, and a resumed one is not told again what its transcript says it was told. A row
    of its own, not the memory row, so a new conversation never takes the memory section out of
    the prompt and puts it back."""
    memory = require(ctx[MEMORY], Touched, "on-touch: memory")
    asides = require(ctx[ASIDES], Asides, "on-touch: asides")
    transcript = require(ctx[TRANSCRIPT], Transcript, "on-touch: transcript")
    access = require(ctx[ACCESS], _Access, "on-touch: access")
    told = OnTouch(memory, transcript)
    yield asides.add(told)
    yield access.before_write(told.before_write)


@component(inject=(SYSTEM, HOST, TRANSCRIPT, TOOLS))
def auto(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills a `memory-auto` row: `use = "memory:auto"`. Claude Code's auto memory: how the model
    keeps memories of its own across conversations, in the project's auto memory directory
    (`host.auto_memory`), and its MEMORY.md index, a section of the system prompt read at a
    conversation's first reading of the prompt and kept for the rest of it (`AutoMemory`); and the
    `memory` tool that saves, reads and deletes them, registered with `runs="memory"`: it runs in
    bh-02's own process, outside the jail, writes only beneath that directory through no link, and
    is never asked about (`approval`). The tool is this row's, so a composition without the row
    has none, and a sub-agent, which never gets this row, never has it. The row depends on
    `transcript` for the index's lifetime: a new conversation (`/clear`, `/compact`) starts a new
    row, which reads the index afresh, and registers the tool again, the same one. Disabling the
    row turns auto memory off; with no directory it adds nothing."""
    system = require(ctx[SYSTEM], _System, "memory-auto: system")
    host = require(ctx[HOST], _Host, "memory-auto: host")
    require(ctx[TRANSCRIPT], Transcript, "memory-auto: transcript")  # its lifetime is this row's
    tools = require(ctx[TOOLS], _Tools, "memory-auto: tools")
    if host.auto_memory:
        directory = Path(host.auto_memory)
        home = Path.home()
        named = f"~/{directory.relative_to(home)}" if directory.is_relative_to(home) else str(directory)
        yield system.add("memory: auto", AutoMemory(directory, named))
        yield tools.register(MEMORY_TOOL, partial(call, directory), runs="memory")
