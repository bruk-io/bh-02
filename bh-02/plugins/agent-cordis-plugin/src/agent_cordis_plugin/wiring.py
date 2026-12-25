"""The rows: the loop, which consumes a model and provides the `loop` value; the transcript;
`tools`, the broker of the tools the model is offered; `system`, the system prompt rows add
sections to; `asides`, the broker of what the model is told beside a call's result; `carried`, the
broker of what rows keep across `/compact`, told after it; `prefaces`, the broker of what the model
is told with the person's message; `access`,
the broker of what is asked before a file is read or written; `executor`, where the loop reads
the prompt and asks `asides`; and the conversation's commands, `/clear` and `/compact`.

The transcript is its own row so the conversation outlives the loop: replace the `model` row
and the loop reloads against the new provider while the conversation carries on. `asides` is
its own row too, depending on nothing, so neither the loop nor a row adding to it reloads the
other, as are `prefaces` and `carried`, and `tools`, so a tool's row restarting (the python
row's) reloads neither the loop nor another tool's row. So is `executor`, so a reloaded loop
keeps the call a stopped reply left running and waits for it. `/clear` and `/compact` are one
row's (`conversation`), over the model, `tools`, the loader, `commands` and `output`, which
depends on neither the loop nor the transcript, which they restart.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol, runtime_checkable

from agent_cordis_plugin.access import Access
from agent_cordis_plugin.conversation import (
    CLEAR,
    COMPACT,
    ConversationConfig,
    Kept,
    Offered,
    Queue,
    Rows,
    Shown,
    clear_conversation,
    compact_conversation,
)
from agent_cordis_plugin.executor import OneAtATime
from agent_cordis_plugin.loop import (
    Aside,
    Asides,
    Asked,
    Confirm,
    Executor,
    LoopModel,
    Model,
    Preface,
    Prefaces,
    Rule,
    System,
    Tools,
    Transcript,
)
from agent_cordis_plugin.system import SystemConfig, SystemPrompt
from agent_cordis_plugin.tools import ToolBroker
from agent_cordis_plugin.transcript import FileTranscript, MemoryTranscript
from bh_02_keys import (
    ACCESS,
    APPROVAL,
    ASIDES,
    CARRIED,
    COMMANDS,
    EXECUTOR,
    JOBS,
    LOADER,
    LOOP,
    MODEL,
    OUTPUT,
    PREFACES,
    SYSTEM,
    TOOLS,
    TRANSCRIPT,
)
from cordis import Context, Inverse, component
from cordis_helpers import Hooks, configured, require

__all__ = [
    "LoopConfig",
    "TranscriptConfig",
    "access",
    "asides",
    "carried",
    "conversation",
    "executor",
    "loop",
    "prefaces",
    "system",
    "tools",
    "transcript",
]


@dataclass(frozen=True, slots=True)
class TranscriptConfig:
    """`path`: a JSONL file to keep the conversation in (a session's), or none to keep it in memory."""

    path: str | None = None


@component(provide=(TRANSCRIPT,))
async def transcript(ctx: Context, config: object) -> AsyncIterator[Inverse]:
    """Fills a `transcript` row: `use = "agent:transcript"`. A file's is entered, so what it has
    queued is written and its file closed when the row leaves (a restart, a retired sub-agent)."""
    settings = configured(config, TranscriptConfig, "transcript")
    if settings.path:
        kept = FileTranscript(settings.path)
        await kept.__aenter__()
        yield partial(kept.__aexit__, None, None, None)
        ctx.set(TRANSCRIPT, kept)
    else:
        ctx.set(TRANSCRIPT, MemoryTranscript())


@dataclass(frozen=True, slots=True)
class LoopConfig:
    """`max_nudges`: how many times one reply feeds a truncated, silent or undecodable step back.
    `requires`: the tools a conversation can't begin without (the shipped layer: `["python"]`),
    waited for at the loop's first request, `wait` seconds at most; a call to a tool restarting
    waits as long. `max_steps`: how many model steps one reply takes before the person is asked
    whether it goes on, as many again for each yes; 0 for no limit.

    Raises:
        TypeError: `requires` is one name, not a list of them.
        ValueError: `max_steps` is not a whole number of at least 0.
    """

    max_nudges: int = 2
    requires: Sequence[str] = ()
    wait: float = 30.0
    max_steps: int = 50

    def __post_init__(self) -> None:
        if isinstance(self.requires, str):
            raise TypeError(
                f"the loop's `requires` is a list of tool names, not one: write `requires = "
                f"[{self.requires!r}]`"
            )
        if isinstance(self.max_steps, bool) or not isinstance(self.max_steps, int) or self.max_steps < 0:
            raise ValueError(
                f"the loop's `max_steps` is {self.max_steps!r}; give it how many model steps a reply takes "
                "before the person is asked whether it goes on, a whole number (50 when left out, 0 for "
                "no limit)"
            )


@component(
    inject=(MODEL, TOOLS, TRANSCRIPT, SYSTEM, APPROVAL, OUTPUT, ASIDES, PREFACES, EXECUTOR), provide=(LOOP,)
)
def loop(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills the `loop` row from a raw model: `use = "agent:loop"`. The model is offered the
    tools rows register (`tools`), read at a conversation's first request once those `requires`
    names have registered; each call runs at once when the `approval` rule says it runs unasked
    (in a runner that confines it), else only on the person's yes (`output.confirm`). A reply asks
    the person (`output.confirm`, never the rule) before it goes past `max_steps` model steps. After
    each call, the functions in `asides` may add an aside to its result; with a message the person
    typed, those in `prefaces` may say something. A call an input makes from the
    Python process (`tools.NAME(...)`) runs the same way, served through `tools.serve`. The
    prompt is read, and `asides` and `prefaces` asked, on `executor`. A new ui reloads this row (through
    `output`), which holds nothing: the transcript, the tools (the Python process's namespace
    among them) and the call in flight on `executor` are rows of their own."""
    settings = configured(config, LoopConfig, "loop")
    model: Model = require(ctx[MODEL], Model, "loop: model")
    offered: Tools = require(ctx[TOOLS], Tools, "loop: tools")
    kept: Transcript = require(ctx[TRANSCRIPT], Transcript, "loop: transcript")
    prompt: System = require(ctx[SYSTEM], System, "loop: system")
    approval: Rule = require(ctx[APPROVAL], Rule, "loop: approval")
    output: Confirm = require(ctx[OUTPUT], Confirm, "loop: output")
    asides: Asides = require(ctx[ASIDES], Asides, "loop: asides")
    executor: Executor = require(ctx[EXECUTOR], Executor, "loop: executor")
    prefacing: Prefaces = require(ctx[PREFACES], Prefaces, "loop: prefaces")
    looped = LoopModel(
        model,
        offered,
        kept,
        Asked(approval, output),
        settings.max_nudges,
        prompt,
        asides,
        executor=executor,
        prefaces=prefacing,
        requires=settings.requires,
        wait=settings.wait,
        output=output,
        max_steps=settings.max_steps,
    )
    ctx.set(LOOP, looped)
    yield offered.serve(looped.nested)  # an input's `tools.NAME(...)` runs as the model's calls do


@component(provide=(TOOLS,))
def tools(ctx: Context, config: object) -> None:
    """Fills a `tools` row: `use = "agent:tools"`. A broker (CONTRACTS.md: tools): a row with a
    tool for the model yields `tools.register(spec, run)` (and says where a call runs and how
    one is shown), and the loop offers every registered spec, in name order, and runs each call
    through the tool its name has. It depends on nothing, so a tool's row coming, going or
    restarting reloads neither the loop nor another tool's row."""
    ctx.set(TOOLS, ToolBroker())


@component(provide=(SYSTEM,))
def system(ctx: Context, config: object) -> None:
    """Fills a `system` row: `use = "agent:system"`. The system prompt: who the model is, where
    it is working, then the sections rows add (`system.add`): the memory row's instructions, how
    to extend bh-02. A broker (CONTRACTS.md: system), depending on its config alone, so a row
    adding a section, or leaving, reloads nothing."""
    ctx.set(SYSTEM, SystemPrompt(configured(config, SystemConfig, "system")))


@component(provide=(ASIDES,))
def asides(ctx: Context, config: object) -> None:
    """Fills an `asides` row: `use = "agent:asides"`. A broker (CONTRACTS.md: asides): a row
    with something to tell the model beside a call's result yields `asides.add(fn)`, and the
    loop calls each `fn({"name", "input", "result", "touched"}) -> str` after every call it runs,
    on `executor`. Each adds an aside or says nothing ('' ); none changes the result, so they
    compose in any order."""
    ctx.set(ASIDES, Hooks[Aside]())


@component(provide=(PREFACES,))
def prefaces(ctx: Context, config: object) -> None:
    """Fills a `prefaces` row: `use = "agent:prefaces"`. A broker (CONTRACTS.md: prefaces): a row
    with something to tell the model with the person's message yields `prefaces.add(fn)`, and the
    loop calls each `fn({"message"}) -> str` with what the person typed, on `executor`. Each says
    something or nothing (''); they compose in any order. It depends on nothing, so neither the loop
    nor a row adding to it reloads the other."""
    ctx.set(PREFACES, Hooks[Preface]())


@component(provide=(CARRIED,))
def carried(ctx: Context, config: object) -> None:
    """Fills a `carried` row: `use = "agent:carried"`. A broker (CONTRACTS.md: carried): a row
    with something to say of what it keeps across `/compact` (the python row: the names its
    namespace holds) yields `carried.add(fn)`, and `/compact` calls each `fn() -> str` as it
    runs, putting the lines in the summary request and in the new conversation's first message.
    Each says one line or nothing (''); they compose in any order. It depends on nothing, so a
    row adding to it, or leaving, reloads neither the conversation nor another row."""
    ctx.set(CARRIED, Hooks[Callable[[], str]]())


@component(provide=(ACCESS,))
def access(ctx: Context, config: object) -> None:
    """Fills an `access` row: `use = "agent:access"`. A broker (CONTRACTS.md: access): a row with
    something to say before a file is opened yields `access.before_read(fn)` or
    `access.before_write(fn)`, and a tool asks (`refusal(kind, path)`) before it opens one for a
    call: the python tool before an input's own Python opens a file in the project. It depends
    on nothing, so neither a tool's row nor a row asking reloads the other."""
    ctx.set(ACCESS, Access())


@component(provide=(EXECUTOR,))
def executor(ctx: Context, config: object) -> None:
    """Fills an `executor` row: `use = "agent:executor"`. Where the loop reads the prompt and
    asks `asides` (CONTRACTS.md: executor): off the event loop, in a daemon thread, one call at
    a time, a call a stopped reply left running waited for before the next begins. It depends
    on nothing, so a loop reloaded by `/clear` or `/model` keeps it, and waits for that call
    rather than starting beside it."""
    ctx.set(EXECUTOR, OneAtATime())


@runtime_checkable
class _Registrar(Protocol):
    """What a row that offers commands needs of the `commands` value (CONTRACTS.md: commands)."""

    def register(
        self, spec: Mapping[str, Any], run: Callable[[str], Awaitable[Any]]
    ) -> Callable[[], None]: ...


@component(inject=(MODEL, TOOLS, CARRIED, LOADER, COMMANDS, OUTPUT, JOBS))
def conversation(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills a `conversation` row: `use = "agent:conversation"`. `/clear` and `/compact`, a new
    conversation each, written over the transcript row's file in one step, the old kept beside
    it (`.bak`, `.bak.2`, ...). `/clear`'s is empty, and the loop, the transcript and the python
    row restart (`clear`); `/compact [WHAT TO KEEP]`'s begins from the model's summary (in
    `timeout` seconds: Ctrl-C stops only a reply; a note says so as it begins), and the
    loop and the transcript restart, the python row keeping its namespace.

    It depends on neither the loop nor the transcript, which it restarts. It finds the
    conversation's file from the transcript row as the loader mounted it (`loader.rows`), and
    queues each restart in `jobs`, never running it in the chat row's task, which it reloads; a
    restart that fails is told to the person there: the new conversation is written by then."""
    settings = configured(config, ConversationConfig, "conversation")
    model: Model = require(ctx[MODEL], Model, "conversation: model")
    offered: Offered = require(ctx[TOOLS], Offered, "conversation: tools")
    carried: Kept = require(ctx[CARRIED], Kept, "conversation: carried")
    published: Any = ctx[LOADER]  # the host's wrapper of cordis's Loader: `status`, `rows`, `restart`
    loader: Rows = require(published, Rows, "conversation: loader")
    commands: _Registrar = require(ctx[COMMANDS], _Registrar, "conversation: commands")
    output: Shown = require(ctx[OUTPUT], Shown, "conversation: output")
    jobs: Queue = require(ctx[JOBS], Queue, "conversation: jobs")
    compacting = partial(
        compact_conversation,
        model=model,
        tools=offered,
        carried=carried,
        loader=loader,
        output=output,
        config=settings,
        jobs=jobs,
    )
    yield commands.register(CLEAR, partial(clear_conversation, loader=loader, config=settings, jobs=jobs))
    yield commands.register(COMPACT, compacting)
