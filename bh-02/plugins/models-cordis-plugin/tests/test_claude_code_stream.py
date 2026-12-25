"""One step's raw stream events folded into chunks, from the Messages API's wire shapes; no process."""

from models_cordis_plugin.claude_code import Step, cost_of, plain_name, visible
from models_cordis_plugin.claude_code.testing import FakeStep, events_for


def _fold(step: FakeStep) -> tuple[Step, list[dict[str, object]]]:
    folded = Step()
    chunks = [chunk for event in events_for(step) for chunk in folded.take(event)]
    return folded, chunks + folded.finish()


def test_text_streams_as_it_comes_then_usage_stop_and_the_message() -> None:
    folded, chunks = _fold(
        FakeStep([{"type": "text", "text": "Hello there"}], input_tokens=50, output_tokens=7)
    )
    texts = [c["text"] for c in chunks if c["type"] == "text"]
    assert texts == ["Hello", " there"]
    usage = [c for c in chunks if c["type"] == "usage"]
    assert usage[0]["input_tokens"] == 50 and usage[0]["partial"] is True and usage[0]["output_tokens"] == 0
    assert usage[1]["output_tokens"] == 7 and "partial" not in usage[1]
    assert {"type": "stop", "reason": "end_turn"} in chunks
    assert chunks[-1] == {
        "type": "message",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "Hello there"}]},
    }
    assert folded.ended and folded.model == "claude-sonnet-5" and folded.stop == "end_turn"
    assert all("cost_usd" in u for u in usage)  # a model the price table lists


def test_each_usage_chunk_names_the_model_that_answered() -> None:
    """The id comes from `message_start` and rides on every part, for the loop's step record."""
    folded, chunks = _fold(FakeStep([{"type": "text", "text": "Hello"}], input_tokens=50, output_tokens=7))
    usage = [c for c in chunks if c["type"] == "usage"]
    assert len(usage) == 2 and {u["model"] for u in usage} == {folded.model} == {"claude-sonnet-5"}
    assert next(c for c in chunks if c["type"] == "text").keys() == {"type", "text"}  # only usage says it


def test_a_tool_call_is_one_chunk_under_the_loop_s_name_and_the_message_keeps_claude_code_s() -> None:
    call = {"type": "tool_use", "id": "toolu_1", "name": "mcp__bh__python", "input": {"code": "print(1)"}}
    folded, chunks = _fold(FakeStep([{"type": "text", "text": "\n\n"}, call], stop="tool_use"))
    assert [c for c in chunks if c["type"] == "tool_call"] == [
        {"type": "tool_call", "id": "toolu_1", "name": "python", "input": {"code": "print(1)"}}
    ]
    assert folded.calls == ["toolu_1"] and not folded.undecodable
    message = chunks[-1]["message"]
    assert message == {"role": "assistant", "content": [call]}  # the blank text block is not replayed
    assert not visible(message)


def test_arguments_that_do_not_decode_are_the_call_s_error() -> None:
    bad = {"type": "tool_use", "id": "toolu_2", "name": "mcp__bh__python", "raw": '{"code": '}
    folded, chunks = _fold(FakeStep([bad], stop="tool_use"))
    (call,) = [c for c in chunks if c["type"] == "tool_call"]
    assert "not valid JSON" in call["error"] and folded.undecodable


def test_a_call_whose_arguments_are_incomplete_is_held_until_the_step_s_end_is_known() -> None:
    """A call block closed with its arguments cut off is not a chunk yet: only a stop reason
    says the step finished with it (Claude Code closes a stream it will retry the same way,
    with no stop reason). A good call is not held, nor is what comes before a held one."""
    good = {"type": "tool_use", "id": "toolu_1", "name": "mcp__bh__python", "input": {"code": "1"}}
    bad = {"type": "tool_use", "id": "toolu_2", "name": "mcp__bh__python", "raw": '{"code": '}
    after = {"type": "text", "text": "and"}
    events = events_for(FakeStep([good, bad, after], stop="tool_use"))
    folded = Step()
    assert [e["type"] for e in events[-2:]] == ["message_delta", "message_stop"]
    before_end = [c for e in events[:-2] for c in folded.take(e)]
    assert [c.get("id") for c in before_end if c["type"] == "tool_call"] == ["toolu_1"]
    assert not [c for c in before_end if c["type"] == "text"]  # after the held call: held too
    released = folded.take(events[-2])  # message_delta: a stop reason, so the step is finished
    assert [c["type"] for c in released] == ["tool_call", "text", "text"] and "error" in released[0]
    assert folded.take(events[-1]) == [] and folded.undecodable


def test_a_call_cut_off_by_a_close_with_no_stop_reason_is_never_released() -> None:
    call = {"type": "tool_use", "id": "toolu_1", "name": "mcp__bh__python", "input": {"code": "1+1"}}
    events = events_for(FakeStep([call], stop="tool_use"))
    closed = [*events[:3], {"type": "content_block_stop", "index": 0}, {"type": "message_stop"}]
    folded = Step()
    assert [c for e in closed for c in folded.take(e) if c["type"] != "usage"] == []
    assert folded.ended and folded.stop is None


def test_thinking_streams_and_keeps_its_signature_for_replay() -> None:
    thought = {"type": "thinking", "thinking": "let me see", "signature": "sig=="}
    _, chunks = _fold(FakeStep([thought, {"type": "text", "text": "ok"}]))
    assert {"type": "thinking", "text": "let me see"} in chunks
    assert chunks[-1]["message"]["content"][0] == thought


def test_a_step_stopped_before_its_end_has_partial_usage_and_no_stop() -> None:
    folded = Step()
    for event in events_for(FakeStep([{"type": "text", "text": "abcdef"}]))[:3]:
        folded.take(event)
    finish = folded.finish()
    assert [c["type"] for c in finish] == ["message"] and not folded.ended


def test_cost_and_names() -> None:
    assert cost_of("claude-haiku-4-5-20251001", {"input_tokens": 1_000_000}) == 1.0
    assert cost_of("a-model-nobody-priced", {"input_tokens": 1}) is None
    assert plain_name("mcp__bh__python") == "python" and plain_name("Bash") == "Bash"


def test_a_one_hour_cache_write_is_priced_at_twice_input_and_a_five_minute_one_at_1_25() -> None:
    written = {"cache_creation_input_tokens": 1_000_000}
    split = {"ephemeral_5m_input_tokens": 600_000, "ephemeral_1h_input_tokens": 400_000}
    assert cost_of("claude-haiku-4-5", written) == 1.25  # no split reported: all five-minute
    assert cost_of("claude-haiku-4-5", written | {"cache_creation_1h_input_tokens": 400_000}) == 1.55
    assert cost_of("claude-haiku-4-5", written | {"cache_creation": split}) == 1.55


def _start(usage: dict[str, object]) -> dict[str, object]:
    return {"type": "message_start", "message": {"id": "m", "model": "claude-haiku-4-5", "usage": usage}}


def test_the_split_the_api_reports_is_in_the_usage_chunks_and_prices_them() -> None:
    folded = Step()
    split = {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1_000_000}
    (first,) = folded.take(_start({"cache_creation_input_tokens": 1_000_000, "cache_creation": split}))
    assert first["cache_creation_1h_input_tokens"] == 1_000_000 and first["cost_usd"] == 2.0
    folded.take(
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 0}}
    )
    assert [c for c in folded.finish() if c["type"] == "usage"] == []  # nothing grew since


def test_usage_without_the_split_says_nothing_of_it() -> None:
    (first,) = Step().take(_start({"cache_creation_input_tokens": 1_000_000}))
    assert "cache_creation_1h_input_tokens" not in first and first["cost_usd"] == 1.25
