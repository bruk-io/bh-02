"""Recall in a composition: the agent plugin's loop over a scripted model, the memory plugin's
rows, and a tool that says which files it opened. Rows are named by entry point; no plugin is
imported.

A memory the person's message needs is told with it, one about a file a call opened with the
call's result, each once a conversation, and the person is shown its name."""

import asyncio
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any

import pytest

from bh_02_keys import HOST, LOOP, MODEL, OUTPUT, RECALL_CHOOSER, RUNNER, TOOLS, TRANSCRIPT
from cordis import Context, FiberState, Inverse, component
from cordis.composition import Entry, Tree
from cordis.loader import Booted, boot
from cordis_helpers import PluginResolver

type Json = Mapping[str, Any]

_WITH_MESSAGE = "told the model with your message: Recalled from memory: "
_WITH_RESULT = "told the model with this result: Recalled from memory: "


class _Model:
    """A model that plays its script, one step per request."""

    def __init__(self, *steps: Sequence[Json]) -> None:
        self.steps = list(steps)
        self.requests: list[list[Json]] = []

    async def complete(self, messages: Sequence[Json], tools: Sequence[Json]) -> AsyncIterator[Json]:
        self.requests.append([dict(message) for message in messages])
        for chunk in self.steps.pop(0):
            yield chunk


class _Screen:
    async def confirm(self, question: Json) -> bool:
        return False

    async def show(self, events: AsyncIterator[Json]) -> None:
        async for _ in events:
            pass


class _Runner:
    def report(self) -> Mapping[str, str]:
        return {"fs_write": "enforced", "network": "enforced"}


class _Host:
    def __init__(self, auto_memory: str) -> None:
        self.auto_memory = auto_memory


@component(provide=(MODEL,))
def fake_model(ctx: Context, config: Mapping[str, Any]) -> None:
    ctx.set(MODEL, config["model"])


@component(provide=(OUTPUT,))
def fake_output(ctx: Context, config: object) -> None:
    ctx.set(OUTPUT, _Screen())


@component(provide=(RUNNER,))
def fake_runner(ctx: Context, config: object) -> None:
    ctx.set(RUNNER, _Runner())


@component(provide=(HOST,))
def fake_host(ctx: Context, config: Mapping[str, Any]) -> None:
    ctx.set(HOST, _Host(config["auto_memory"]))


@component(inject=(TOOLS,))
def opening_tool(ctx: Context, config: Mapping[str, Any]) -> Iterator[Inverse]:
    """A tool `open` that runs nothing and says it opened the file the call names, under the
    project: what the python tool says of the files an input opened."""
    spec = {
        "name": "open",
        "description": "Open a file of the project.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
    }
    root = Path(config["root"])

    async def run(input: Json) -> Json:
        return {"content": "opened", "touched": [str(root / str(input["path"]))]}

    yield ctx[TOOLS].register(spec, run)


class _EveryName:
    """A chooser of a test's own: by words it names a memory there is none of, then each it is
    offered, last first and twice over; by path, each it is offered."""

    def by_words(self, message: str, memories: Sequence[Json]) -> list[str]:
        names = sorted((memory["name"] for memory in memories), reverse=True)
        return ["made-up", *(name for name in names for _ in (1, 2))]

    def by_paths(self, paths: Sequence[PurePath], memories: Sequence[Json]) -> list[str]:
        return [memory["name"] for memory in memories]


@component(provide=(RECALL_CHOOSER,))
def own_chooser(ctx: Context, config: object) -> None:
    ctx.set(RECALL_CHOOSER, _EveryName())


def _memory(directory: Path, name: str, description: str, body: str, *paths: str) -> None:
    listed = "".join(f'  - "{path}"\n' for path in paths)
    front = f"description: {description}\n" + (f"paths:\n{listed}" if paths else "")
    directory.mkdir(exist_ok=True)
    (directory / f"{name}.md").write_text(f"---\n{front}---\n{body}\n")


def _opens(path: str) -> list[Json]:
    return [{"type": "tool_call", "id": path, "name": "open", "input": {"path": path}}]


_END = [{"type": "text", "text": "done"}, {"type": "stop", "reason": "end_turn"}]


async def _booted(
    tmp_path: Path,
    model: _Model,
    *,
    memory: bool = True,
    auto: bool = True,
    chooser: str = "memory:chooser",
) -> Booted:
    """The composition over `tmp_path`: the project, a home and managed policy that hold nothing,
    and the auto memory directory `memory` (`memory=False`: the host names none). `auto` is
    whether the `memory-auto` row is in it, `chooser` what fills `recall-chooser`."""
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    where = str(tmp_path / "memory") if memory else ""
    config = {"root": str(project), "home": str(home), "managed": str(home / "none.md")}
    rows = [
        Entry("loop", "agent:loop"),
        Entry("tools", "agent:tools"),
        Entry("transcript", "agent:transcript", config={"path": None}),
        Entry("model", f"{__name__}:fake_model", config={"model": model}),
        Entry("system", "agent:system", config={"root": str(project)}),
        Entry("asides", "agent:asides"),
        Entry("prefaces", "agent:prefaces"),
        Entry("access", "agent:access"),
        Entry("executor", "agent:executor"),
        Entry("output", f"{__name__}:fake_output"),
        Entry("runner", f"{__name__}:fake_runner"),
        Entry("approval", "runner:approval"),
        Entry("host", f"{__name__}:fake_host", config={"auto_memory": where}),
        Entry("opening", f"{__name__}:opening_tool", config={"root": str(project)}),
        Entry("commands", "commands:registry"),
        Entry("memory", "memory:files", config=config),
        Entry("recall-chooser", chooser),
        *([Entry("memory-auto", "memory:auto")] if auto else []),
    ]
    async with asyncio.timeout(60):
        booted = await boot(Tree(tuple(rows), frozendict()), resolver=PluginResolver())
        await booted.runtime.settle()
    states = {}
    for row in rows:
        fiber = booted.loader.fiber_of(row.id)
        assert fiber is not None
        states[row.id] = (fiber.state, fiber.outcome)
    assert all(state is FiberState.ACTIVE for state, _ in states.values()), states
    return booted


async def _reply(booted: Booted, message: str) -> list[str]:
    """The notes the person was shown in the reply to `message`, which they typed."""
    loop = booted.runtime.root.get(LOOP)
    assert loop is not None
    async with asyncio.timeout(60):
        events = [event async for event in loop.reply(message, typed=message)]
    return [str(e["text"]) for e in events if e.get("type") == "note"]


def _entries(booted: Booted, role: str) -> list[Json]:
    transcript = booted.runtime.root.get(TRANSCRIPT)
    assert transcript is not None
    return [message for message in transcript.messages if message.get("role") == role]


def _names(texts: Sequence[str]) -> list[str]:
    """The names each telling tells, from its first line."""
    return [
        name
        for text in texts
        for name in text.split("\n")[0].removeprefix("Recalled from memory: ").split(", ")
    ]


def _recalled_notes(notes: Sequence[str]) -> list[str]:
    return [note for note in notes if "Recalled from memory" in note]


async def test_a_message_and_a_file_a_call_opened_are_each_told_the_memory_that_matches_once(
    tmp_path: Path,
) -> None:
    memory = tmp_path / "memory"
    _memory(memory, "deploy-steps", "How to deploy to staging", "Run `make ship`.", "deploy/**")
    _memory(memory, "api-style", "Handler conventions", "Return early.", "src/api/**")
    model = _Model(_opens("src/api/a.py"), _opens("deploy/run.sh"), _END, _opens("src/api/b.py"), _END)
    booted = await _booted(tmp_path, model)
    notes = await _reply(booted, "how do we deploy to staging?")
    [asked] = _entries(booted, "user")
    [preface] = asked["prefaces"]
    assert _names([preface]) == ["deploy-steps"] and "> Run `make ship`." in preface
    assert preface in str(model.requests[0][-1]["content"])  # the model read it with the message
    first, second = _entries(booted, "tool")
    [aside] = first["asides"]
    assert _names([aside]) == ["api-style"] and "> Return early." in aside and aside in first["content"]
    assert second["asides"] == []  # told by its words: not again for its path
    assert _recalled_notes(notes) == [f"{_WITH_MESSAGE}deploy-steps", f"{_WITH_RESULT}api-style"]
    again = await _reply(booted, "deploy to staging again, and the handler conventions")
    assert "prefaces" not in _entries(booted, "user")[-1] and not _recalled_notes(again)
    assert _entries(booted, "tool")[-1]["asides"] == []
    await booted.runtime.shutdown()


async def test_a_new_conversation_is_told_again(tmp_path: Path) -> None:
    _memory(tmp_path / "memory", "deploy-steps", "How to deploy to staging", "Run it.")
    booted = await _booted(tmp_path, _Model(_END, _END))
    for _ in range(2):
        await _reply(booted, "deploy to staging")
        [asked] = _entries(booted, "user")
        assert _names(asked["prefaces"]) == ["deploy-steps"]
        async with asyncio.timeout(60):
            await booted.loader.revise(Entry("transcript", "agent:transcript", config={"path": None}))
            await booted.runtime.settle()
        assert _entries(booted, "user") == []
    await booted.runtime.shutdown()


async def test_a_chooser_of_a_layer_s_own_decides_what_is_told_five_at_a_time_and_each_once(
    tmp_path: Path,
) -> None:
    for name in "abcdefg":
        _memory(tmp_path / "memory", name, "unrelated", f"body {name}")
    booted = await _booted(
        tmp_path, _Model(_opens("x"), _opens("x"), _END), chooser=f"{__name__}:own_chooser"
    )
    await _reply(booted, "anything")
    [asked] = _entries(booted, "user")
    assert _names(asked["prefaces"]) == ["g", "f", "e", "d", "c"]
    first, second = _entries(booted, "tool")
    assert _names(first["asides"]) == ["a", "b"] and second["asides"] == []
    await booted.runtime.shutdown()


@pytest.mark.parametrize(("auto", "memory"), [(False, True), (True, False)], ids=["no-row", "no-directory"])
async def test_without_the_memory_auto_row_or_a_directory_for_it_nothing_is_recalled(
    tmp_path: Path, auto: bool, memory: bool
) -> None:
    _memory(tmp_path / "memory", "deploy-steps", "How to deploy to staging", "Run it.", "**")
    booted = await _booted(tmp_path, _Model(_opens("a"), _END), auto=auto, memory=memory)
    notes = await _reply(booted, "deploy to staging")
    [asked] = _entries(booted, "user")
    [opened] = _entries(booted, "tool")
    assert "prefaces" not in asked and opened["asides"] == [] and not _recalled_notes(notes)
    await booted.runtime.shutdown()
