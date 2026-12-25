"""The rows driven by hand."""

from pathlib import Path
from typing import Any

import pytest

from agent_cordis_plugin import (
    FileTranscript,
    LoopConfig,
    LoopModel,
    MemoryTranscript,
    OneAtATime,
    ToolBroker,
    TranscriptConfig,
    asides,
    carried,
    executor,
    loop,
    prefaces,
    transcript,
)
from bh_02_keys import (
    APPROVAL,
    ASIDES,
    CARRIED,
    EXECUTOR,
    LOOP,
    MODEL,
    OUTPUT,
    PREFACES,
    SYSTEM,
    TOOLS,
    TRANSCRIPT,
)
from cordis_helpers import Hooks, configured, resolve


class _Model:
    def complete(self, messages: object, tools: object) -> None: ...


class _System:
    def text(self) -> str:
        return ""


class _Rule:
    def unasked(self, question: object) -> bool:
        return False


class _Person:
    async def confirm(self, question: object) -> bool:
        return False


async def test_transcript_binds_an_empty_conversation(brought_up: Any) -> None:
    rt, _ = await brought_up(transcript)
    kept = rt.root.get(TRANSCRIPT)
    assert isinstance(kept, MemoryTranscript) and kept.messages == ()
    await rt.shutdown()


async def test_loop_binds_a_model_over_what_it_was_given(brought_up: Any) -> None:
    served: list[object] = []
    removed: list[object] = []

    class Served(ToolBroker):
        def serve(self, nested):  # type: ignore[no-untyped-def]
            served.append(nested)
            remove = super().serve(nested)

            def removing() -> None:
                removed.append(nested)
                remove()

            return removing

    rt, row = await brought_up(
        loop,
        {
            MODEL: _Model(),
            TOOLS: Served(),
            TRANSCRIPT: MemoryTranscript(),
            SYSTEM: _System(),
            APPROVAL: _Rule(),
            OUTPUT: _Person(),
            ASIDES: Hooks(),
            PREFACES: Hooks(),
            EXECUTOR: OneAtATime(),
        },
    )
    looped = rt.root.get(LOOP)
    assert isinstance(looped, LoopModel)
    assert served == [looped.nested] and removed == []  # serves the calls an input makes (`tools.serve`)
    row.retire()
    await row
    assert removed == served and rt.root.get(LOOP) is None
    await rt.shutdown()


async def test_asides_binds_an_empty_broker(brought_up: Any) -> None:
    rt, _ = await brought_up(asides)
    broker = rt.root.get(ASIDES)
    assert isinstance(broker, Hooks) and list(broker) == []
    await rt.shutdown()


async def test_prefaces_binds_an_empty_broker_that_depends_on_nothing(brought_up: Any) -> None:
    assert not resolve("agent:prefaces").inject
    rt, _ = await brought_up(prefaces)
    broker = rt.root.get(PREFACES)
    assert isinstance(broker, Hooks) and list(broker) == []
    assert rt.root.get(ASIDES) is None
    await rt.shutdown()


async def test_carried_binds_an_empty_broker_that_depends_on_nothing(brought_up: Any) -> None:
    assert not resolve("agent:carried").inject
    rt, _ = await brought_up(carried)
    broker = rt.root.get(CARRIED)
    assert isinstance(broker, Hooks) and list(broker) == []
    await rt.shutdown()


async def test_executor_binds_one_that_runs_a_call_at_a_time(brought_up: Any) -> None:
    rt, _ = await brought_up(executor)
    assert isinstance(rt.root.get(EXECUTOR), OneAtATime)
    await rt.shutdown()


async def test_a_transcript_with_a_path_is_kept_in_the_file_and_read_back(
    tmp_path: Path, brought_up: Any
) -> None:
    path = str(tmp_path / "transcript.jsonl")
    rt, row = await brought_up(transcript, config=TranscriptConfig(path=path))
    first = rt.root.get(TRANSCRIPT)
    assert isinstance(first, FileTranscript)
    first.append({"role": "user", "content": "hi"})
    first.append({"role": "assistant", "content": "hello", "provider": {"role": "assistant", "x": 1}})
    await first.flush()  # appended in memory at once, in the file once its thread has written it
    again = FileTranscript(path)  # a resumed session
    assert again.messages == first.messages
    # entered, so the row's leaving writes what is queued and closes the file
    first.append({"role": "user", "content": "last"})
    row.retire()
    await row
    assert FileTranscript(path).messages == first.messages and rt.root.get(TRANSCRIPT) is None
    await rt.shutdown()


def test_the_loop_s_max_steps_is_50_and_a_bad_one_says_what_to_write() -> None:
    assert configured(None, LoopConfig, "loop").max_steps == 50
    assert configured({"max_steps": 0}, LoopConfig, "loop").max_steps == 0
    for bad in (-1, 2.5, "50", True):
        with pytest.raises(ValueError, match="max_steps.*a whole number"):
            configured({"max_steps": bad}, LoopConfig, "loop")
