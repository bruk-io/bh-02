"""The `memory` tool in a composition: the agent plugin's loop, tools and system over a scripted
model, and the runner plugin's approval rule over a runner that reports what it is told, with the
`memory-auto` row and no python tool at all. Rows are named by entry point; no plugin is imported.

The model saves, reads and deletes a memory; none of the three is asked about, whether the runner
confines or not, while another tool run in bh-02's own process (`runs="host"`) is asked in both;
and the next conversation's prompt lists what was saved."""

import asyncio
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from bh_02_keys import HOST, LOOP, MODEL, OUTPUT, RUNNER, SYSTEM, TOOLS
from cordis import Context, FiberState, Inverse, Key, component
from cordis.composition import Entry, Tree
from cordis.loader import Booted, boot
from cordis_helpers import PluginResolver

type Json = Mapping[str, Any]

_ENFORCED = {"fs_write": "enforced", "network": "enforced"}
_UNENFORCED = {"fs_write": "unenforced", "network": "unenforced"}


class _Model:
    """A model that plays its script, one step per request, and keeps the tools it was offered."""

    def __init__(self, *steps: Sequence[Json]) -> None:
        self.steps = list(steps)
        self.offered: list[list[str]] = []

    async def complete(self, messages: Sequence[Json], tools: Sequence[Json]) -> AsyncIterator[Json]:
        self.offered.append([str(tool["name"]) for tool in tools])
        for chunk in self.steps.pop(0):
            yield chunk


class _Screen:
    """The `output`: every question put to the person, and a no to each."""

    def __init__(self) -> None:
        self.asked: list[Json] = []

    async def confirm(self, question: Json) -> bool:
        self.asked.append(question)
        return False

    async def show(self, events: AsyncIterator[Json]) -> None:
        async for _ in events:
            pass


class _Runner:
    def __init__(self, grades: Mapping[str, str]) -> None:
        self.grades = grades

    def report(self) -> Mapping[str, str]:
        return self.grades


class _Host:
    def __init__(self, auto_memory: str) -> None:
        self.auto_memory = auto_memory


@component(provide=(MODEL,))
def fake_model(ctx: Context, config: Mapping[str, Any]) -> None:
    ctx.set(MODEL, config["model"])


@component(provide=(OUTPUT,))
def fake_output(ctx: Context, config: Mapping[str, Any]) -> None:
    ctx.set(OUTPUT, config["screen"])


@component(provide=(RUNNER,))
def fake_runner(ctx: Context, config: Mapping[str, Any]) -> None:
    ctx.set(RUNNER, _Runner(config["grades"]))


@component(provide=(HOST,))
def fake_host(ctx: Context, config: Mapping[str, Any]) -> None:
    ctx.set(HOST, _Host(config["auto_memory"]))


async def _elsewhere(input: Json) -> Json:
    return {"content": "ran in bh-02's own process"}


@component(inject=(TOOLS,))
def host_tool(ctx: Context, config: object) -> Iterator[Inverse]:
    """Another tool that runs in bh-02's own process: `runs="host"`, which is always asked."""
    spec = {"name": "elsewhere", "description": "Runs on the host.", "parameters": {"type": "object"}}
    yield ctx[TOOLS].register(spec, _elsewhere, runs="host")


def _call(id: str, tool: str, input: Json | None = None) -> Json:
    return {"type": "tool_call", "id": id, "name": tool, "input": input or {}}


_END = [{"type": "text", "text": "done"}, {"type": "stop", "reason": "end_turn"}]
_SAVE = {
    "action": "save",
    "name": "prefers-tabs",
    "type": "feedback",
    "description": "Tabs, not spaces",
    "body": "Use tabs.",
}


async def _booted(
    model: _Model, screen: _Screen, grades: Mapping[str, str], memory: Path | None, *, auto: bool = True
) -> Booted:
    """The composition; `memory` is the host's `auto_memory` (None: it names none), and `auto` is
    whether the `memory-auto` row is in it. The memory files it reads are the test's own: a project,
    a home and a managed policy that hold none."""
    nothing = memory.parent / "nothing" if memory else Path("/nonexistent")
    files = {"root": str(nothing), "home": str(nothing), "managed": str(nothing / "none.md")}
    rows = [
        Entry("loop", "agent:loop"),
        Entry("tools", "agent:tools"),
        Entry("transcript", "agent:transcript", config={"path": None}),
        Entry("model", f"{__name__}:fake_model", config={"model": model}),
        Entry("system", "agent:system", config={"root": "."}),
        Entry("asides", "agent:asides"),
        Entry("prefaces", "agent:prefaces"),
        Entry("access", "agent:access"),
        Entry("executor", "agent:executor"),
        Entry("output", f"{__name__}:fake_output", config={"screen": screen}),
        Entry("runner", f"{__name__}:fake_runner", config={"grades": grades}),
        Entry("approval", "runner:approval"),
        Entry("host", f"{__name__}:fake_host", config={"auto_memory": str(memory) if memory else ""}),
        Entry("elsewhere", f"{__name__}:host_tool"),
        Entry("commands", "commands:registry"),
        Entry("memory", "memory:files", config=files),
        Entry("recall-chooser", "memory:chooser"),
        *([Entry("memory-auto", "memory:auto")] if auto else []),
    ]
    async with asyncio.timeout(30):
        booted = await boot(Tree(tuple(rows), frozendict()), resolver=PluginResolver())
        await booted.runtime.settle()
    states = {}
    for row in rows:
        fiber = booted.loader.fiber_of(row.id)
        assert fiber is not None
        states[row.id] = (fiber.state, fiber.outcome)
    assert all(state is FiberState.ACTIVE for state, _ in states.values()), states
    return booted


def _held(booted: Booted, key: Key[Any, Any]) -> Any:
    """What the composition holds under `key`."""
    value = booted.runtime.root.get(key)
    assert value is not None, key.name
    return value


async def _reply(booted: Booted, message: str) -> list[str]:
    """What the tools answered to the message, in order."""
    async with asyncio.timeout(30):
        events = [event async for event in _held(booted, LOOP).reply(message)]
    return [str(e["content"]) for e in events if e.get("type") == "tool_result"]


@pytest.mark.parametrize("grades", [_ENFORCED, _UNENFORCED], ids=["jailed", "no-jail"])
async def test_the_model_saves_reads_and_deletes_a_memory_unasked_with_no_python_tool_at_all(
    tmp_path: Path, grades: Mapping[str, str]
) -> None:
    memory = tmp_path / "memory"
    memory.mkdir()
    model = _Model(
        [_call("1", "memory", _SAVE), _call("2", "memory", {"action": "read", "name": "prefers-tabs"})],
        _END,
        [_call("3", "memory", {"action": "delete", "name": "prefers-tabs"}), _call("4", "elsewhere")],
        _END,
    )
    screen = _Screen()
    booted = await _booted(model, screen, grades, memory)
    saved, read = await _reply(booted, "remember that I like tabs")
    assert saved.startswith("saved the memory 'prefers-tabs'") and "Use tabs." in read
    assert (memory / "MEMORY.md").read_text() == "- [prefers-tabs](prefers-tabs.md): Tabs, not spaces\n"
    assert "memory" in model.offered[0] and "python" not in model.offered[0]
    deleted, elsewhere = await _reply(booted, "forget it")
    assert deleted.startswith("deleted the memory 'prefers-tabs'")
    assert (
        sorted(p.name for p in memory.iterdir()) == ["MEMORY.md"] and not (memory / "MEMORY.md").read_text()
    )
    # the memory tool was never put to the person; the other host tool was, and a no ran nothing
    assert [question["name"] for question in screen.asked] == ["elsewhere"]
    assert screen.asked[0]["runs"] == "host" and elsewhere.startswith("denied")
    await booted.runtime.shutdown()


async def test_the_next_conversation_s_prompt_lists_a_saved_memory_in_the_index(tmp_path: Path) -> None:
    memory = tmp_path / "memory"
    memory.mkdir()
    model = _Model([_call("1", "memory", _SAVE)], _END)
    booted = await _booted(model, _Screen(), _ENFORCED, memory)
    system = _held(booted, SYSTEM)
    before = system.text()
    assert "MEMORY.md is not there yet" in before
    [saved] = await _reply(booted, "remember that I like tabs")
    assert saved.startswith("saved")
    assert "prefers-tabs" not in system.text()  # this conversation's prompt is fixed
    async with asyncio.timeout(30):
        await booted.loader.revise(Entry("memory-auto", "memory:auto"))  # `/clear`: a new conversation
        await booted.runtime.settle()
    assert "Auto memory:" in system.text()
    assert "- [prefers-tabs](prefers-tabs.md): Tabs, not spaces" in system.text()
    await booted.runtime.shutdown()


@pytest.mark.parametrize(("auto", "named"), [(False, True), (True, False)], ids=["no-row", "no-directory"])
async def test_without_the_memory_auto_row_or_a_directory_for_it_there_is_no_memory_tool(
    tmp_path: Path, auto: bool, named: bool
) -> None:
    """The tool is the row's: a composition without the row (a sub-agent's is one, always) has
    none, and so has one whose host names no auto memory directory."""
    booted = await _booted(_Model(_END), _Screen(), _ENFORCED, tmp_path if named else None, auto=auto)
    assert _held(booted, TOOLS).get("memory") is None
    await booted.runtime.shutdown()
