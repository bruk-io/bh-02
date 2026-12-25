"""The rows: memory, provided under `memory`, which adds what loads at launch to the system prompt
(`system.add`) and offers `/memory`; what loads on demand for the files an input opened, added
to `asides`; auto memory, a section of the system prompt for each conversation, the `memory` tool
that keeps it, and the recall of its memories (`prefaces`, `asides`); and the chooser of what is
recalled, under `recall-chooser`."""

from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePath
from typing import Any, Protocol, runtime_checkable

from bh_02_keys import (
    ACCESS,
    ASIDES,
    COMMANDS,
    HOST,
    MEMORY,
    PREFACES,
    RECALL_CHOOSER,
    SYSTEM,
    TOOLS,
    TRANSCRIPT,
)
from cordis import Context, Inverse, component
from cordis_helpers import configured, require
from memory_cordis_plugin.auto import AutoMemory
from memory_cordis_plugin.directory import call
from memory_cordis_plugin.keeping import MEMORY as MEMORY_TOOL
from memory_cordis_plugin.listing import SPEC, listing
from memory_cordis_plugin.memory import Memory, MemoryConfig
from memory_cordis_plugin.recall import Chooser, Recall, Topic, by_paths, by_words
from memory_cordis_plugin.touch import Asides, OnTouch, Transcript
from memory_cordis_plugin.touch import Memory as Touched

__all__ = ["auto", "chooser", "files", "on_touch"]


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


@dataclass(frozen=True, slots=True)
class _Shipped:
    """The `recall-chooser` value the `recall-chooser` row binds: the words of a message, and the
    globs of a memory's `paths` (`recall`)."""

    by_words: Callable[[str, Sequence[Topic]], Sequence[str]] = by_words
    by_paths: Callable[[Sequence[PurePath], Sequence[Topic]], Sequence[str]] = by_paths


@component(provide=(RECALL_CHOOSER,))
def chooser(ctx: Context, config: object) -> None:
    """Fills a `recall-chooser` row: `use = "memory:chooser"`. Which memories a message, or the
    files a call opened, need (CONTRACTS.md: recall-chooser). A row of its own, so a layer of
    yours can put another in its place."""
    ctx.set(RECALL_CHOOSER, _Shipped())


@runtime_checkable
class _Places(Protocol):
    """What the auto memory row needs of the `memory` value (CONTRACTS.md: memory): the project's
    root, first of the two."""

    def places(self) -> tuple[Path, Path]: ...


@runtime_checkable
class _Prefaces(Protocol):
    """What the auto memory row needs of the `prefaces` value (CONTRACTS.md: prefaces): a function
    added, and its remover back."""

    def add(self, fn: Callable[[Mapping[str, Any]], str]) -> Callable[[], None]: ...


@component(inject=(SYSTEM, HOST, TRANSCRIPT, TOOLS, MEMORY, ASIDES, PREFACES, RECALL_CHOOSER))
def auto(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills a `memory-auto` row: `use = "memory:auto"`. Claude Code's auto memory: how the model
    keeps memories of its own across conversations, in the project's auto memory directory
    (`host.auto_memory`), and its MEMORY.md index, a section of the system prompt read at a
    conversation's first reading of the prompt and kept for the rest of it (`AutoMemory`); and the
    `memory` tool that saves, reads and deletes them, registered with `runs="memory"`: it runs in
    bh-02's own process, outside the jail, writes only beneath that directory through no link, and
    is never asked about (`approval`). It also recalls (`Recall`): the memories the person's
    message needs go to the model with it (`prefaces`), and those about the files a call opened go
    with its result (`asides`), as the `recall-chooser` value names them. The tool and recall are
    this row's, so a composition without the row has neither, and a sub-agent, which never gets
    this row, never has them. The row depends on `transcript` for the index's lifetime: a new
    conversation (`/clear`, `/compact`) starts a new row, which reads the index afresh, registers
    the tool again, the same one, and has told no memory. It depends on `memory` for the
    project's root, so disabling the `memory` row turns auto memory off too, as disabling this row
    does; with no directory it adds nothing."""
    system = require(ctx[SYSTEM], _System, "memory-auto: system")
    host = require(ctx[HOST], _Host, "memory-auto: host")
    transcript = require(ctx[TRANSCRIPT], Transcript, "memory-auto: transcript")
    tools = require(ctx[TOOLS], _Tools, "memory-auto: tools")
    memory = require(ctx[MEMORY], _Places, "memory-auto: memory")
    asides = require(ctx[ASIDES], Asides, "memory-auto: asides")
    prefaces = require(ctx[PREFACES], _Prefaces, "memory-auto: prefaces")
    choosing = require(ctx[RECALL_CHOOSER], Chooser, "memory-auto: recall-chooser")
    if host.auto_memory:
        directory = Path(host.auto_memory)
        home = Path.home()
        named = f"~/{directory.relative_to(home)}" if directory.is_relative_to(home) else str(directory)
        yield system.add("memory: auto", AutoMemory(directory, named))
        yield tools.register(MEMORY_TOOL, partial(call, directory), runs="memory")
        recall = Recall(directory, memory.places()[0], choosing, transcript)
        yield prefaces.add(recall.preface)
        yield asides.add(recall.aside)
