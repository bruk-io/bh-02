"""The rows: `agents`, outside, which binds `asker` and registers the `agent` and `agent_wait`
tools, each `agent` call mounting a child in a sealed realm; and, inside each child's realm,
`output` (the child's, over `asker`) and `child` (its type's section of the prompt, and its loop
passed to the run that mounted it).

A child is a realm component used (`ctx.use`) from the agents row's context with every key
isolated but `runner`, `approval`, `host` and `asker`: the family's keys and every key a child
row declares, so a row can't read the parent's value of anything it names. The realm resolves
its rows by name (so this plugin imports no other), uses each, and binds a `loader` of its own
over them. It is the agents row's child, so the row unloading retires every child it still holds.
"""

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache, partial
from typing import Any, Protocol, runtime_checkable

from bh_02_keys import (
    ACCESS,
    APPROVAL,
    ASIDES,
    ASKER,
    CARRIED,
    COMMANDS,
    DONE,
    EXECUTOR,
    FRAME,
    HOST,
    INPUT,
    JOBS,
    LIFECYCLE,
    LOADER,
    LOOP,
    MEMORY,
    MODEL,
    MODELS,
    OUTPUT,
    ROSTER,
    RUNNER,
    SESSION,
    SYSTEM,
    TOOLS,
    TRANSCRIPT,
)
from cordis import Component, Context, Fiber, Inverse, Key, component
from cordis.composition import Entry
from cordis_helpers import (
    configured,
    describe,
    dismiss,
    mounted,
    require,
    resolve,
    sealed,
    waiting_on,
)
from subagents_cordis_plugin.agents import (
    AGENT,
    AGENT_SEND,
    AGENT_STOP,
    AGENT_WAIT,
    Agents,
    AgentsConfig,
    Asker,
    Confirm,
    Field,
    Hand,
    Labelled,
    Loop,
    Output,
    Roster,
    Rows,
    section,
)
from subagents_cordis_plugin.child import ChildRow, prefixed
from subagents_cordis_plugin.kinds import read_types, type_names

__all__ = ["ChildConfig", "OutputConfig", "child", "output", "parent", "status"]

# What a child's realm reads from outside (decision-0002): its python tool's runner, the one
# approval rule, what the jail keeps from the model, and the asker over the parent's output.
_EXPOSED: tuple[Key[Any, Any], ...] = (RUNNER, APPROVAL, HOST, ASKER)

# The family's keys, sealed in every child beside whatever its rows declare: a row one of them
# uses in turn may read a key none of them names.
_FAMILY: tuple[Key[Any, Any], ...] = (
    ACCESS,
    ASIDES,
    CARRIED,
    COMMANDS,
    DONE,
    EXECUTOR,
    FRAME,
    INPUT,
    JOBS,
    LIFECYCLE,
    LOADER,
    LOOP,
    MEMORY,
    MODEL,
    MODELS,
    OUTPUT,
    ROSTER,
    SESSION,
    SYSTEM,
    TOOLS,
    TRANSCRIPT,
)


@runtime_checkable
class _Registrar(Protocol):
    """What the agents row needs of the `tools` value (CONTRACTS.md: tools): a tool registered,
    and its remover back."""

    def register(
        self,
        spec: Mapping[str, Any],
        run: Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]],
        *,
        runs: str = ...,
        show: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = ...,
    ) -> Callable[[], None]: ...


@runtime_checkable
class _Trusted(Protocol):
    """What the agents row needs of the `host` value (CONTRACTS.md: host): bh-02's config
    directories, the only places a type file is read from."""

    @property
    def trusted(self) -> tuple[str, ...]: ...


@runtime_checkable
class _Sections(Protocol):
    """What a row adding to the prompt needs of the `system` value (CONTRACTS.md: system)."""

    def add(self, name: str, section: Callable[[], str]) -> Callable[[], None]: ...


@runtime_checkable
class _Commands(Protocol):
    """What the agents row needs of the `commands` value (CONTRACTS.md: commands): a command
    registered, and a note for the stop notice after Ctrl-C, each with its remover back."""

    def register(
        self, spec: Mapping[str, Any], run: Callable[[str], Awaitable[str]]
    ) -> Callable[[], None]: ...
    def on_stop(self, note: Callable[[], str]) -> Callable[[], None]: ...


@runtime_checkable
class _Asides(Protocol):
    """What a child's row needs of its `asides` value (CONTRACTS.md: asides): a function added."""

    def add(self, fn: Callable[[Mapping[str, Any]], str]) -> Callable[[], None]: ...


_AGENTS: Mapping[str, str] = {
    "name": "agents",
    "help": "list the running sub-agents, end them, or say how to watch one",
    "usage": "[stop [NAME] | watch NAME]",
}


@dataclass(frozen=True, slots=True)
class _Mounted:
    """A child's row, as its realm's `loader` lists it."""

    entry: Entry


@dataclass(slots=True)
class _Realm:
    """A child's own `loader` (CONTRACTS.md: loader): its rows, their states, and a restart."""

    rows: Mapping[str, _Mounted]
    components: Mapping[str, Component[Any]]
    fibers: dict[str, Fiber] = field(default_factory=dict)
    ctx: Context | None = None  # the realm's own, once it is up

    def mount(self, ctx: Context) -> None:
        self.ctx = ctx
        for rid in self.rows:
            self._use(ctx, rid)

    def _use(self, ctx: Context, rid: str) -> None:
        self.fibers[rid] = mounted(ctx, self.components[rid], dict(self.rows[rid].entry.config))

    def entries(self) -> Sequence[Entry]:
        return [mounted.entry for mounted in self.rows.values()]

    def status(self) -> dict[str, str]:
        return {rid: describe(fiber) for rid, fiber in self.fibers.items()}

    def explain(self, rid: str) -> str:
        """A row's state, and what an inactive one waits on."""
        if (fiber := self.fibers.get(rid)) is None:
            return f"no row {rid!r}; the rows are {', '.join(sorted(self.fibers))}"
        state = describe(fiber)
        waits = waiting_on(fiber) if state == "inactive" else []
        return f"{rid} {state}" + (f", waiting on {', '.join(waits)}" if waits else "")

    async def restart(self, *rids: str) -> None:
        """Start the rows named afresh, together: all are down before any comes back.

        Raises:
            LookupError: a name is no row of this realm.
        """
        if self.ctx is None or any(rid not in self.fibers for rid in rids):
            raise LookupError(f"no such row in {', '.join(rids)}; the rows are {', '.join(self.fibers)}")
        await asyncio.gather(*(dismiss(self.fibers[rid]) for rid in dict.fromkeys(rids)))
        for rid in dict.fromkeys(rids):
            self._use(self.ctx, rid)


@dataclass(frozen=True, slots=True)
class _Child:
    """A mounted child: its realm's fiber, retired to end it, and its realm's rows, read to say
    why it never came up."""

    fiber: Fiber
    realm: _Realm

    async def retire(self) -> None:
        await dismiss(self.fiber)

    def stalled(self) -> str:
        """Each of its rows that is not up, and why: its state, and what an inactive one waits on."""
        said = [f"{self.fiber.name} failed: {self.fiber.outcome!r}"] if self.fiber.outcome is not None else []
        said += [self.realm.explain(rid) for rid, state in self.realm.status().items() if state != "active"]
        return "; ".join(said)


type _Resolve = Callable[[str], Component[Any]]


async def _mount(ctx: Context, found: _Resolve, name: str, rows: Sequence[ChildRow]) -> _Child:
    """Mount child `name` under the agents row's fiber: a sealed realm over `rows`, each row's
    fiber named by its id."""
    components = {row.id: dataclasses.replace(found(row.use), name=row.id) for row in rows}
    realm = _Realm({row.id: _Mounted(Entry(row.id, row.use, config=row.config)) for row in rows}, components)

    @component(provide=(LOADER,), name=prefixed(name))
    def sealed_realm(inside: Context, config: object) -> None:
        inside.set(LOADER, realm)
        realm.mount(inside)

    declared = (key for made in components.values() for key in (*made.inject, *made.provide))
    child = _Child(mounted(sealed(ctx, (*_FAMILY, *declared), exposed=_EXPOSED), sealed_realm), realm)
    try:
        await child.fiber
    except BaseException:  # re-raised: a cancelled start leaves no child behind
        await child.retire()
        raise
    return child


@runtime_checkable
class _StatusSink(Protocol):
    """What the agents status row needs of the `frame` value (CONTRACTS.md: frame)."""

    def status(self, field: str, text: str, *shorter: str) -> Callable[[], None]: ...


@component(
    inject=(TOOLS, SYSTEM, OUTPUT, LOADER, HOST, COMMANDS, MODEL), provide=(ASKER, ROSTER), name="parent"
)
def parent(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills an `agents` row: `use = "subagents:parent"`. Binds `asker` (a confirm-only view of the
    parent's `output`, for its children) and `roster` (how many children run, for the status bar),
    registers the `agent`, `agent_wait`, `agent_send` and `agent_stop` tools
    (`runs="harness"`: bh-02's own, unasked exactly when the runner confines) and tells the model
    of them in the `system` section `agents`. Each `agent` call mounts one child beneath this
    row, of a type read from bh-02's config directories (`host.trusted`) or shipped,
    from the rows the parent's loader mounted (`loader.rows`, as `config.rows` names them),
    drives its reply and retires it; unloading this row cancels every background run and retires
    every child still up. It consumes `model` for its lifetime alone: a model switch (`/model`) reloads
    it, ending the children, whose reports would land in another conversation."""
    settings = configured(config, AgentsConfig, "agents")
    tools = require(ctx[TOOLS], _Registrar, "agents: tools")
    system = require(ctx[SYSTEM], _Sections, "agents: system")
    output: Output = require(ctx[OUTPUT], Output, "agents: output")
    published: Any = ctx[LOADER]  # the host's handle over cordis's Loader: `rows`
    loader: Rows = require(published, Rows, "agents: loader")
    host = require(ctx[HOST], _Trusted, "agents: host")
    commands = require(ctx[COMMANDS], _Commands, "agents: commands")
    ctx.set(ASKER, Asker(output))
    types = partial(read_types, host.trusted, settings.tools)
    run = Agents(loader, partial(_mount, ctx, cache(resolve)), output, types, settings)
    ctx.set(ROSTER, run.roster())
    yield run.held()
    yield tools.register(AGENT, run.agent, runs="harness")
    yield tools.register(AGENT_WAIT, run.agent_wait, runs="harness")
    yield tools.register(AGENT_SEND, run.agent_send, runs="harness")
    yield tools.register(AGENT_STOP, run.agent_stop, runs="harness")
    yield commands.register(_AGENTS, run.command)
    yield commands.on_stop(run.stop_note)
    # the section names the types there are as a conversation begins (read on the executor)
    yield system.add("agents", lambda: section(type_names(host.trusted, settings.tools)))


@component(inject=(ROSTER, FRAME))
def status(ctx: Context, config: object) -> Iterator[Inverse]:
    """Fills an `agents-status` row: `use = "subagents:status"`. Shows the status bar's `agents`
    field, `agents: N running`, while a sub-agent runs (absent at none), following the agents
    row's `roster`. A layer with no ui (no `frame`) leaves it out, as it does the other status
    rows."""
    roster: Roster = require(ctx[ROSTER], Roster, "agents-status: roster")
    frame = require(ctx[FRAME], _StatusSink, "agents-status: frame")
    shown = Field(roster, frame.status)
    yield shown.show()
    yield roster.watch(shown.refresh)


@dataclass(frozen=True, slots=True)
class OutputConfig:
    """`subagents:output`'s config, written by the agents row: the agent's name and type."""

    name: str
    type: str


@component(inject=(ASKER,), provide=(OUTPUT,))
def output(ctx: Context, config: object) -> None:
    """Fills a child's `output` row (`use = "subagents:output"`, inside its realm): its loop's
    `confirm` through `asker`, labelled with the agent's name and type. Nothing else."""
    settings = configured(config, OutputConfig, "output")
    asker: Confirm = require(ctx[ASKER], Confirm, "output: asker")
    ctx.set(OUTPUT, Labelled(asker, settings.name, settings.type))


@dataclass(frozen=True, slots=True)
class ChildConfig:
    """`subagents:child`'s config, written by the agents row: where its loop is passed (`hand`) and
    its type's section of the prompt."""

    hand: Hand
    section: str


@component(inject=(LOOP, SYSTEM, ASIDES))
def child(ctx: Context, config: object) -> Iterator[Inverse]:
    """A child's own row (`use = "subagents:child"`, inside its realm): adds its type's section to
    its prompt (`agent`), an aside that tells it what `agent_send` left for it, and passes its
    loop to the run that mounted it; leaving says it is gone."""
    settings = configured(config, ChildConfig, "agent")
    loop: Loop = require(ctx[LOOP], Loop, "agent: loop")
    system = require(ctx[SYSTEM], _Sections, "agent: system")
    asides = require(ctx[ASIDES], _Asides, "agent: asides")
    yield system.add("agent", lambda: settings.section)
    yield asides.add(settings.hand.aside)
    yield settings.hand.give(loop)
